/**
 * @fileoverview no-space-between-utilities — disallow legacy space-y and space-x margin child-combinator utilities in favor of flex or grid gap.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  isVariantBuilderCall,
  tailwindBase,
  tailwindVariantPrefix,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";

const NAME = "no-space-between-utilities";
// `gap` takes no negative value, so `-space-*` overlap and the `reverse` modifier have no replacement.
const SPACE_UTILITY_RE = /^space-([xy])-(?!reverse$)(.+)$/u;
const OTHER_DISPLAY_RE = /^(?:(?:inline-)?block|inline|contents|flow-root|list-item|(?:inline-)?table(?:-.+)?)$/u;
const FLEX_OR_GRID_RE = /^(?:inline-)?(?:flex|grid)$/u;

interface ClassFragment {
  readonly value: string;
  readonly node: Node;
  readonly tokens: readonly string[];
}

function replacementForSpace(
  fragment: ClassFragment,
  token: string,
  siblings: readonly ClassFragment[],
  container: Node,
): string | null {
  const variant = tailwindVariantPrefix(token);
  const base = tailwindBase(token);
  const match = SPACE_UTILITY_RE.exec(base);
  if (match === null) return null;
  const [, axis, scale] = match;
  if (axis === undefined || scale === undefined) return null;
  // A gap does nothing in another display, including display classes in sibling compositor arguments.
  const coexisting = siblings.filter((other) => other === fragment || !areMutuallyExclusive(fragment.node, other.node, container));
  if (coexisting.some((entry) => entry.tokens.some((t) => OTHER_DISPLAY_RE.test(tailwindBase(t))))) return null;
  // Multiple space-* utilities on one container (e.g. `space-y-4 sm:space-y-6`) cannot be safely replaced one token at a time.
  let spaceCount = 0;
  for (const entry of coexisting) {
    for (const t of entry.tokens) {
      if (SPACE_UTILITY_RE.test(tailwindBase(t))) spaceCount += 1;
      if (spaceCount > 1) return null;
    }
  }
  const hasLayout = fragment.tokens.some((entry) => FLEX_OR_GRID_RE.test(tailwindBase(entry)));
  if (hasLayout) return `${variant}gap-${axis}-${scale}`;
  return axis === "y"
    ? `${variant}flex ${variant}flex-col ${variant}gap-${scale}`
    : `${variant}flex ${variant}gap-${scale}`;
}

// Two fragments are mutually exclusive when they sit in opposite branches of a ternary inside the same container.
function areMutuallyExclusive(left: Node, right: Node, container: Node): boolean {
  const leftAncestors = new Map<Node, Node>();
  for (let child = left, parent = parentOf(left); parent !== null && child !== container; child = parent, parent = parentOf(parent)) {
    leftAncestors.set(parent, child);
  }
  for (let child = right, parent = parentOf(right); parent !== null && child !== container; child = parent, parent = parentOf(parent)) {
    const leftChild = leftAncestors.get(parent);
    if (leftChild !== undefined) {
      return parent.type === "ConditionalExpression" && leftChild !== child &&
        (leftChild === parent.consequent || leftChild === parent.alternate) &&
        (child === parent.consequent || child === parent.alternate);
    }
  }
  return false;
}

function plainStringNode(node: Node, value: string, sourceCode: SourceCode): Node | null {
  if (node.type !== "Literal") return null;
  const raw = sourceCode.getText(node);
  return (raw.startsWith('"') || raw.startsWith("'")) && raw.slice(1, -1) === value ? node : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    hasSuggestions: true,
    docs: {
      description:
        "Disallow legacy `space-y-*` and `space-x-*` margin child-combinator utilities in favor of flex or grid `gap-*`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      spaceBetween:
        "Avoid legacy '{{utility}}'; use flex or grid `gap-*` instead so wrapped layouts, inline children, and hidden children stay predictable. A flex column stretches its children, so add `self-start` to buttons that should keep their width.",
      replaceWithGap: "Replace '{{utility}}' with '{{replacement}}' after verifying container layout.",
    },
  },
  createOnce(context) {
    const reported = new Set<string>();

    const checkFragments = (fragments: readonly ClassFragment[], container: Node, poolSiblings: boolean): void => {
      for (const fragment of fragments) {
        const siblings = poolSiblings ? fragments : [fragment];
        for (const token of fragment.tokens) {
          if (!SPACE_UTILITY_RE.test(tailwindBase(token))) continue;
          const key = `${fragment.node.range[0]}:${fragment.node.range[1]}:${token}`;
          if (reported.has(key)) continue;
          reported.add(key);

          const replacement = replacementForSpace(fragment, token, siblings, container);
          const literal = replacement === null ? null : plainStringNode(fragment.node, fragment.value, context.sourceCode);
          context.report({
            node: fragment.node,
            messageId: "spaceBetween",
            data: { utility: token },
            suggest:
              literal === null || replacement === null
                ? []
                : [
                    {
                      messageId: "replaceWithGap",
                      data: { utility: token, replacement },
                      fix(fixer) {
                        const raw = context.sourceCode.getText(literal);
                        const updated = fragment.value.replace(/\S+/gu, (entry) => (entry === token ? replacement : entry));
                        return fixer.replaceText(literal, `${raw.slice(0, 1)}${updated}${raw.slice(-1)}`);
                      },
                    },
                  ],
          });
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
        const fragments: ClassFragment[] = [];
        visitClassExpression(node.value, (value, fragmentNode) => {
          fragments.push({ value, node: fragmentNode, tokens: classTokens(value) });
        });
        checkFragments(fragments, node, true);
      },
      CallExpression(node: ESTree.CallExpression): void {
        const fragments: ClassFragment[] = [];
        visitClassCompositorArgs(node, (value, fragmentNode) => {
          fragments.push({ value, node: fragmentNode, tokens: classTokens(value) });
        });
        checkFragments(fragments, node, !isVariantBuilderCall(node));
      },
    };
  },
});
