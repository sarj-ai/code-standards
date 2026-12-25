/**
 * @fileoverview no-unnecessary-div-wrapper — report bare unstyled `<div>` elements wrapping a single JSX element.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { jsxClassName, unconditionalClasses } from "../utils/jsx-class-names.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

const NAME = "no-unnecessary-div-wrapper";
const JSX_INDENTATION = /^[ \t]*[\r\n][ \t\r\n]*$/u;
const LAYOUT_CONTAINER = /^(?:inline-)?(?:flex|grid)$/u;
const NON_STRETCH_ALIGNMENT = /^(?:place-)?items-(?!stretch$)/u;
const INLINE_DISPLAY = /(?:^|:)!?(?:inline(?:-|!?$)|contents!?$)/u;
const BLOCK_ELEMENTS: ReadonlySet<string> = new Set([
  "address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset", "figure", "footer", "form",
  "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "main", "nav", "ol", "p", "pre", "section", "table", "ul",
]);
const TRANSPARENT_PARENT_TYPES: ReadonlySet<string> = new Set([
  "ConditionalExpression",
  "JSXExpressionContainer",
  "JSXFragment",
  "LogicalExpression",
]);
const EMPTY_CLASS_COMPOSITOR_NAMES: ReadonlySet<string> = new Set([
  "cn",
  "clsx",
  "cx",
  "twMerge",
  "classnames",
  "classNames",
]);

interface RemovableWrapper {
  readonly node: ESTree.JSXElement;
  readonly child: ESTree.JSXElement;
}

/** The only child of a div without meaningful attributes. */
function wrappedChild(
  { openingElement, children }: ESTree.JSXElement,
  sourceCode: SourceCode,
): ESTree.JSXElement | null {
  if (
    openingElement.selfClosing ||
    openingElement.name.type !== "JSXIdentifier" ||
    openingElement.name.name !== "div" ||
    !hasOnlyNoOpAttributes(openingElement.attributes)
  ) {
    return null;
  }
  const [child, ...rest] = meaningfulChildren(children, sourceCode);
  return rest.length === 0 && child?.type === "JSXElement" ? child : null;
}

function hasOnlyNoOpAttributes(
  attributes: readonly (ESTree.JSXAttribute | ESTree.JSXSpreadAttribute)[],
): boolean {
  for (const attr of attributes) {
    if (attr.type !== "JSXAttribute" || attr.name.type !== "JSXIdentifier") return false;
    if (attr.name.name === "className") {
      if (!isEmptyClassNameValue(attr.value)) return false;
    } else if (attr.name.name === "style") {
      if (!isEmptyStyleValue(attr.value)) return false;
    } else {
      return false;
    }
  }
  return true;
}

function isEmptyClassNameValue(value: ESTree.JSXAttribute["value"]): boolean {
  if (value === null) return false;
  if (value.type === "Literal") {
    return typeof value.value === "string" && value.value.trim().length === 0;
  }
  if (value.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") {
    return false;
  }
  return isEmptyStringOrUndefined(value.expression);
}

function isEmptyStringOrUndefined(node: Node): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier") return expr.name === "undefined";
  if (expr.type === "Literal") {
    return (
      expr.value === null ||
      expr.value === false ||
      (typeof expr.value === "string" && expr.value.trim().length === 0)
    );
  }
  if (expr.type === "TemplateLiteral" && expr.expressions.length === 0) {
    return (expr.quasis[0]?.value.cooked ?? "").trim().length === 0;
  }
  if (expr.type === "CallExpression") {
    const callee = unwrapExpression(expr.callee);
    return (
      callee.type === "Identifier" &&
      EMPTY_CLASS_COMPOSITOR_NAMES.has(callee.name) &&
      expr.arguments.every((arg) => arg.type !== "SpreadElement" && isEmptyStringOrUndefined(arg))
    );
  }
  return false;
}

function isEmptyStyleValue(value: ESTree.JSXAttribute["value"]): boolean {
  if (value?.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") {
    return false;
  }
  const expr = unwrapExpression(value.expression);
  if (expr.type === "ObjectExpression") return expr.properties.length === 0;
  if (expr.type === "Literal") return expr.value === null || expr.value === false;
  return expr.type === "Identifier" && expr.name === "undefined";
}

function meaningfulChildren(
  children: readonly ESTree.JSXChild[],
  sourceCode: SourceCode,
): readonly ESTree.JSXChild[] {
  return children.filter((child) => {
    if (child.type === "JSXText") return !JSX_INDENTATION.test(sourceCode.getText(child));
    return !(child.type === "JSXExpressionContainer" && child.expression.type === "JSXEmptyExpression");
  });
}

/** Whether the wrapper stops its parent stretching the child, or gives a possibly inline child its own row. */
function affectsLayout({ node, child }: RemovableWrapper, sourceCode: SourceCode): boolean {
  let hasSiblings = false;
  let parent: Node | null = node.parent;
  while (
    parent !== null &&
    (TRANSPARENT_PARENT_TYPES.has(parent.type) || isRemovableWrapper(parent, sourceCode))
  ) {
    if (parent.type === "JSXFragment") hasSiblings ||= meaningfulChildren(parent.children, sourceCode).length > 1;
    parent = parentOf(parent);
  }
  if (parent?.type === "JSXElement") {
    const classes = unconditionalClasses(jsxClassName(parent.openingElement));
    if (classes.some((token) => LAYOUT_CONTAINER.test(token))) {
      return !classes.some((token) => NON_STRETCH_ALIGNMENT.test(token));
    }
    hasSiblings ||= meaningfulChildren(parent.children, sourceCode).length > 1;
  }
  return hasSiblings && !isBlockElement(child);
}

/** Enclosing wrappers are removed together, so a reported one gives its child no row. */
function isRemovableWrapper(node: Node, sourceCode: SourceCode): boolean {
  if (node.type !== "JSXElement") return false;
  const child = wrappedChild(node, sourceCode);
  return child !== null && !affectsLayout({ node, child }, sourceCode);
}

function isBlockElement({ openingElement }: ESTree.JSXElement): boolean {
  return openingElement.name.type === "JSXIdentifier" &&
    BLOCK_ELEMENTS.has(openingElement.name.name) &&
    !unconditionalClasses(jsxClassName(openingElement)).some((token) => INLINE_DISPLAY.test(token));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Avoid bare unstyled div wrappers around a single JSX element.",
      url: docsUrl(NAME),
    },
    schema: [],
    hasSuggestions: true,
    messages: {
      unnecessaryDiv:
        "This `<div>` wraps a single JSX element without meaningful attributes. Render the child directly if the wrapper serves no layout or semantic purpose.",
      unwrapDiv: "Remove the redundant JSX wrappers. Check layout and selectors that depend on them.",
    },
  },
  createOnce(context) {
    const removable: RemovableWrapper[] = [];
    let hasLintDirectives = false;

    function reportGroup(group: readonly RemovableWrapper[]): void {
      const [first, ...rest] = group;
      if (first === undefined) return;

      const ranges = group.flatMap(({ node, child }): [number, number][] => [
        [node.range[0], child.range[0]],
        [child.range[1], node.range[1]],
      ]).toSorted((left, right) => left[0] - right[0]);
      context.report({
        node: first.node.openingElement,
        messageId: "unnecessaryDiv",
        suggest: [
          {
            messageId: "unwrapDiv",
            fix: (fixer) => ranges.map((range) => fixer.removeRange(range)),
          },
        ],
      });
      for (const { node } of rest) {
        context.report({ node: node.openingElement, messageId: "unnecessaryDiv" });
      }
    }

    return {
      before() {
        removable.length = 0;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        hasLintDirectives = context.sourceCode.getDisableDirectives().directives.length > 0;
        return undefined;
      },
      JSXElement(node: ESTree.JSXElement) {
        const { openingElement, closingElement, parent } = node;
        const source = context.sourceCode;
        const child = wrappedChild(node, source);
        if (child === null || affectsLayout({ node, child }, source)) return;

        // Keep the child in JSX parsing context rather than exposing a generic arrow ambiguity.
        const canUnwrap =
          !hasLintDirectives &&
          (parent.type === "JSXElement" || parent.type === "JSXFragment") &&
          openingElement.attributes.length === 0 &&
          closingElement !== null &&
          source.getCommentsInside(openingElement).length === 0 &&
          source.getCommentsInside(closingElement).length === 0 &&
          node.children.every((sibling) => sibling === child || sibling.type === "JSXText");
        if (canUnwrap) {
          removable.push({ node, child });
          return;
        }
        context.report({ node: openingElement, messageId: "unnecessaryDiv" });
      },
      "Program:exit"() {
        // Oxlint rejects overlapping and touching suggestion spans.
        let group: RemovableWrapper[] = [];
        let end = -1;
        for (const wrapper of removable.toSorted((left, right) => left.node.range[0] - right.node.range[0])) {
          const [start, stop] = wrapper.node.range;
          if (start > end) {
            reportGroup(group);
            group = [];
          }
          group.push(wrapper);
          end = Math.max(end, stop);
        }
        reportGroup(group);
      },
    };
  },
});
