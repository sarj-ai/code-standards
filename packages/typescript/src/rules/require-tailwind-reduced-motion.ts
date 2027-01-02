/**
 * @fileoverview require-tailwind-reduced-motion — Pair Tailwind infinite animation utilities with motion-safe: or motion-reduce:animate-none.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  isClassFnCall,
  isNestedInsideClassContext,
  tailwindBase,
  tailwindVariantPrefix,
  templateQuasiBoundaryLocks,
} from "../utils/tailwind-fragments.js";

const NAME = "require-tailwind-reduced-motion";

const INFINITE_ANIMATIONS: ReadonlySet<string> = new Set([
  "animate-spin",
  "animate-ping",
  "animate-pulse",
  "animate-bounce",
]);

const REDUCED_MOTION_STOPPERS: ReadonlySet<string> = new Set([
  "animate-none",
  "animate-[none]",
  "[animation:none]",
  "hidden",
  "invisible",
]);

const ARBITRARY_ANIMATION_RE =
  /^(?:animate-\[(?<value>[^\]]+)\]|\[animation(?:-iteration-count)?:(?<property>[^\]]+)\])$/iu;
const INFINITE_KEYWORD_RE = /(?:^|[\s_,])infinite(?:$|[\s_,])/iu;

const VARIANT_FACTORY_FNS: ReadonlySet<string> = new Set(["cva", "tv"]);
const VARIANT_SKIP_KEYS: ReadonlySet<string> = new Set(["defaultVariants"]);

interface ParsedToken {
  readonly raw: string;
  readonly base: string;
  readonly variants: readonly string[];
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Pair Tailwind infinite animation utilities with motion-safe: or motion-reduce:animate-none.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      unguardedAnimation:
        "Pair Tailwind infinite animation '{{utility}}' with 'motion-reduce:animate-none' or prefix it with 'motion-safe:' to respect prefers-reduced-motion.",
    },
  },
  createOnce(context) {
    const reportedNodes = new Set<string>();

    function reportFragment(node: Node, value: string, inheritedGuards: readonly ParsedToken[]): void {
      const key = `${node.range[0]}:${node.range[1]}`;
      if (reportedNodes.has(key)) return;
      const tokens = parseFragmentTokens(node, value);
      if (tokens.length === 0) return;

      const guards = [...inheritedGuards, ...tokens.filter(isMotionReduceGuard)];
      const unguarded = tokens.filter(
        (token) => isInfiniteAnimation(token) && !isGuarded(token, guards),
      );
      if (unguarded.length === 0) return;

      reportedNodes.add(key);
      const unique = [...new Set(unguarded.map((token) => token.raw))];
      context.report({
        node,
        messageId: "unguardedAnimation",
        data: { utility: unique.join(" ") },
      });
    }

    function checkTemplate(
      node: ESTree.TemplateLiteral,
      inheritedGuards: readonly ParsedToken[],
      objectKeys: boolean,
    ): void {
      const guards = mergeGuards(inheritedGuards, collectUnconditionalGuards(node, objectKeys));
      for (const quasi of node.quasis) {
        reportFragment(quasi, quasi.value.cooked ?? quasi.value.raw, guards);
      }
      for (const expr of node.expressions) {
        checkNode(expr, guards, false);
      }
    }

    function checkArray(
      node: ESTree.ArrayExpression,
      inheritedGuards: readonly ParsedToken[],
      objectKeys: boolean,
    ): void {
      const guards = mergeGuards(inheritedGuards, collectUnconditionalGuards(node, objectKeys));
      for (const element of node.elements) {
        if (element != null && element.type !== "SpreadElement") {
          checkNode(element, guards, objectKeys);
        }
      }
    }

    function checkNode(
      rawNode: Node | null | undefined,
      inheritedGuards: readonly ParsedToken[],
      objectKeys: boolean,
    ): void {
      if (rawNode == null) return;
      const node = unwrapExpression(rawNode);
      switch (node.type) {
        case "JSXExpressionContainer":
          checkNode(node.expression, inheritedGuards, objectKeys);
          return;
        case "Literal":
          if (typeof node.value === "string") reportFragment(node, node.value, inheritedGuards);
          return;
        case "TemplateLiteral":
          checkTemplate(node, inheritedGuards, objectKeys);
          return;
        case "BinaryExpression":
          if (node.operator === "+") {
            const guards = mergeGuards(inheritedGuards, collectUnconditionalGuards(node, false));
            checkNode(node.left, guards, false);
            checkNode(node.right, guards, false);
          }
          return;
        case "ConditionalExpression":
          checkNode(node.consequent, inheritedGuards, objectKeys);
          checkNode(node.alternate, inheritedGuards, objectKeys);
          return;
        case "LogicalExpression":
          if (node.operator !== "&&") checkNode(node.left, inheritedGuards, objectKeys);
          checkNode(node.right, inheritedGuards, objectKeys);
          return;
        case "ArrayExpression":
          checkArray(node, inheritedGuards, objectKeys);
          return;
        case "ObjectExpression":
          checkObject(node, inheritedGuards, objectKeys);
          return;
        case "CallExpression":
          if (isClassFnCall(node)) checkCompositorCall(node, inheritedGuards);
          return;
        default:
          return;
      }
    }

    function checkObject(
      node: ESTree.ObjectExpression,
      inheritedGuards: readonly ParsedToken[],
      objectKeys: boolean,
    ): void {
      const baseGuards = !objectKeys ? collectVariantBuilderBaseGuards(node) : [];
      const guards = mergeGuards(inheritedGuards, baseGuards);
      for (const property of node.properties) {
        if (property.type !== "Property") continue;
        if (objectKeys) {
          if (!property.computed && property.key.type === "Literal" && typeof property.key.value === "string") {
            reportFragment(property.key, property.key.value, guards);
          }
          continue;
        }
        if (isSkippedVariantKey(property)) continue;
        checkNode(property.value, guards, false);
      }
    }

    function checkCompositorCall(
      node: ESTree.CallExpression,
      inheritedGuards: readonly ParsedToken[],
    ): void {
      const isVariantBuilder =
        node.callee.type === "Identifier" && VARIANT_FACTORY_FNS.has(node.callee.name);
      const objectKeys = !isVariantBuilder;
      const ownGuards = collectCallBaseGuards(node, isVariantBuilder);
      const guards = mergeGuards(inheritedGuards, ownGuards);
      for (const arg of node.arguments) {
        if (arg.type !== "SpreadElement") {
          checkNode(arg, guards, objectKeys);
        }
      }
    }

    return {
      before() {
        reportedNodes.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='className']"(node: ESTree.JSXAttribute): void {
        checkNode(node.value, [], false);
      },
      CallExpression(node: ESTree.CallExpression): void {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        checkCompositorCall(node, []);
      },
    };
  },
});

function parseFragmentTokens(node: Node, value: string): readonly ParsedToken[] {
  const rawTokens = classTokens(value);
  if (rawTokens.length === 0) return [];
  const { lockFirst, lockLast } = templateQuasiBoundaryLocks(node, value);
  const parsed: ParsedToken[] = [];
  for (let index = 0; index < rawTokens.length; index += 1) {
    if ((index === 0 && lockFirst) || (index === rawTokens.length - 1 && lockLast)) continue;
    const raw = rawTokens[index];
    if (raw === undefined) continue;
    const prefix = tailwindVariantPrefix(raw);
    parsed.push({
      raw,
      base: tailwindBase(raw),
      variants: splitVariantSegments(prefix),
    });
  }
  return parsed;
}

function splitVariantSegments(prefix: string): readonly string[] {
  if (prefix === "") return [];
  const segments: string[] = [];
  let bracketDepth = 0;
  let parenDepth = 0;
  let escaped = false;
  let start = 0;
  for (let index = 0; index < prefix.length; index += 1) {
    const ch = prefix[index];
    if (escaped) {
      escaped = false;
      continue;
    }
    if (ch === "\\") {
      escaped = true;
      continue;
    }
    if (ch === "[") bracketDepth += 1;
    else if (ch === "]") bracketDepth = Math.max(0, bracketDepth - 1);
    else if (ch === "(") parenDepth += 1;
    else if (ch === ")") parenDepth = Math.max(0, parenDepth - 1);
    else if (ch === ":" && bracketDepth === 0 && parenDepth === 0) {
      if (index > start) segments.push(prefix.slice(start, index));
      start = index + 1;
    }
  }
  return segments;
}

function isInfiniteAnimation(token: ParsedToken): boolean {
  if (INFINITE_ANIMATIONS.has(token.base)) return true;
  const groups = ARBITRARY_ANIMATION_RE.exec(token.base)?.groups;
  if (groups === undefined) return false;
  const { value, property } = groups;
  const payload = value ?? property;
  return payload !== undefined && INFINITE_KEYWORD_RE.test(payload);
}

function isMotionReduceGuard(token: ParsedToken): boolean {
  return token.variants.includes("motion-reduce") && REDUCED_MOTION_STOPPERS.has(token.base);
}

function isGuarded(token: ParsedToken, guards: readonly ParsedToken[]): boolean {
  if (token.variants.includes("motion-safe") || token.variants.includes("motion-reduce")) {
    return true;
  }
  const animVariants = new Set(token.variants);
  return guards.some((guard) =>
    guard.variants.every((variant) => variant === "motion-reduce" || animVariants.has(variant)),
  );
}

function mergeGuards(
  inherited: readonly ParsedToken[],
  added: readonly ParsedToken[],
): readonly ParsedToken[] {
  return added.length === 0 ? inherited : [...inherited, ...added];
}

function collectCallBaseGuards(
  node: ESTree.CallExpression,
  isVariantBuilder: boolean,
): readonly ParsedToken[] {
  const guards: ParsedToken[] = [];
  if (isVariantBuilder) {
    const [first] = node.arguments;
    if (first != null && first.type !== "SpreadElement") {
      guards.push(...collectUnconditionalGuards(first, false));
    }
    return guards;
  }
  for (const arg of node.arguments) {
    if (arg.type !== "SpreadElement") {
      guards.push(...collectUnconditionalGuards(arg, true));
    }
  }
  return guards;
}

function collectVariantBuilderBaseGuards(node: ESTree.ObjectExpression): readonly ParsedToken[] {
  for (const property of node.properties) {
    if (
      property.type === "Property" &&
      !property.computed &&
      property.key.type === "Identifier" &&
      property.key.name === "base"
    ) {
      return collectUnconditionalGuards(property.value, false);
    }
  }
  return [];
}

function collectUnconditionalGuards(
  rawNode: Node,
  objectKeys: boolean,
): readonly ParsedToken[] {
  const node = unwrapExpression(rawNode);
  if (node.type === "Literal" && typeof node.value === "string") {
    return parseFragmentTokens(node, node.value).filter(isMotionReduceGuard);
  }
  if (node.type === "TemplateLiteral") {
    return node.quasis.flatMap((quasi) =>
      parseFragmentTokens(quasi, quasi.value.cooked ?? quasi.value.raw).filter(isMotionReduceGuard),
    );
  }
  if (node.type === "BinaryExpression" && node.operator === "+") {
    return [
      ...collectUnconditionalGuards(node.left, false),
      ...collectUnconditionalGuards(node.right, false),
    ];
  }
  if (node.type === "ArrayExpression") {
    const out: ParsedToken[] = [];
    for (const element of node.elements) {
      if (element != null && element.type !== "SpreadElement") {
        out.push(...collectUnconditionalGuards(element, objectKeys));
      }
    }
    return out;
  }
  if (node.type === "CallExpression" && isClassFnCall(node)) {
    const isVariantBuilder =
      node.callee.type === "Identifier" && VARIANT_FACTORY_FNS.has(node.callee.name);
    return collectCallBaseGuards(node, isVariantBuilder);
  }
  if (node.type === "ObjectExpression" && !objectKeys) {
    return collectVariantBuilderBaseGuards(node);
  }
  return [];
}

function isSkippedVariantKey(property: ObjectPropertyNode): boolean {
  return (
    !property.computed &&
    ((property.key.type === "Identifier" && VARIANT_SKIP_KEYS.has(property.key.name)) ||
      (property.key.type === "Literal" &&
        typeof property.key.value === "string" &&
        VARIANT_SKIP_KEYS.has(property.key.value)))
  );
}
