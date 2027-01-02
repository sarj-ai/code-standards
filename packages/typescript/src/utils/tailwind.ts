/**
 * @fileoverview tailwind — shared className-position helpers, so the Tailwind rules visit string literals, template quasis, and class compositors alike.
 */

import type { ESTree, Node, ObjectPropertyNode, SourceCode } from "../types.js";
import { localValue } from "./stable-value-binding.js";

/** Call expressions whose string arguments hold Tailwind className fragments. */
export const TAILWIND_CLASS_FUNCTIONS: ReadonlySet<string> = new Set([
  "cn",
  "clsx",
  "cva",
  "tv",
  "cx",
  "twMerge",
  "classnames",
  "classNames",
]);

const VARIANT_BUILDERS: ReadonlySet<string> = new Set(["cva", "tv"]);
const DESIGN_SYSTEM_PATH_RE =
  /(?:^|[/\\])(?:components[/\\](?:ui|design-system)|design-system)[/\\]/u;

export const COLOR_PREFIXES =
  "text|bg|border(?:-[trblxyse])?|ring(?:-offset)?|fill|stroke|from|via|to|divide|decoration|placeholder|accent|caret|shadow|outline";
export const COLOR_FN = "rgba?|hsla?|hwb|oklch|oklab|lab|lch|color";
export const OPACITY_MODIFIER = "(?:/(?:\\d{1,3}|\\[[^\\]]+\\]))?";
/** A utility whose bracket value is one raw color: `bg-[#075e54]`, `text-[color:rgb(0_0_0)]`. */
export const ARBITRARY_COLOR_RE = new RegExp(
  `^(?:${COLOR_PREFIXES})-\\[(?:color:)?(?:#[0-9a-fA-F]{3,8}|(?:${COLOR_FN})\\([^\\]]*\\))\\]${OPACITY_MODIFIER}$`,
  "i",
);

/** `var(--x)` or `env(..)` in a class, where Tailwind writes a space as `_`. */
export const CSS_CUSTOM_PROP_RE = /(?<![a-z\d-])(?:var\(\s*--|env\()/u;

export const tailwindVariantPrefix = (token: string): string => {
  let bracketDepth = 0;
  let parenthesisDepth = 0;
  let escaped = false;
  let end = 0;
  for (let index = 0; index < token.length; index += 1) {
    const character = token[index];
    if (escaped) {
      escaped = false;
      continue;
    }
    if (character === "\\") {
      escaped = true;
      continue;
    }
    if (character === "[") bracketDepth += 1;
    else if (character === "]") bracketDepth = Math.max(0, bracketDepth - 1);
    else if (character === "(") parenthesisDepth += 1;
    else if (character === ")") parenthesisDepth = Math.max(0, parenthesisDepth - 1);
    else if (character === ":" && bracketDepth === 0 && parenthesisDepth === 0) end = index + 1;
  }
  return token.slice(0, end);
};

export const tailwindBase = (token: string): string =>
  token.slice(tailwindVariantPrefix(token).length).replace(/^!/u, "").replace(/!$/u, "");

/** Split a className string into its non-empty class tokens. */
export const classTokens = (value: string): readonly string[] =>
  value.split(/\s+/u).filter(Boolean);

/** Whether a Tailwind utility carries either a v3 leading (`!p-4`) or v4 trailing (`p-4!`) important modifier. */
export function hasTailwindImportant(token: string): boolean {
  const utility = token.slice(tailwindVariantPrefix(token).length);
  return utility.length > 1 && (utility.startsWith("!") || utility.endsWith("!"));
}

/** Whether a file belongs to a design-system primitive directory (`components/ui`, `design-system`). */
export function isDesignSystemFile(filename: string): boolean {
  return DESIGN_SYSTEM_PATH_RE.test(filename);
}

/** Whether a call expression invokes a known Tailwind class compositor (`cn`, `clsx`, `cva`, `tv`, etc.). */
export function isClassCompositorCall(node: ESTree.CallExpression): boolean {
  return node.callee.type === "Identifier" && TAILWIND_CLASS_FUNCTIONS.has(node.callee.name);
}

/** Whether a call expression invokes a variant builder (`cva` or `tv`). */
export function isVariantBuilderCall(node: ESTree.CallExpression): boolean {
  return node.callee.type === "Identifier" && VARIANT_BUILDERS.has(node.callee.name);
}

/** Visit every static className string fragment inside a className expression, leaving nested calls to the CallExpression visitor. */
export function visitClassExpression(
  node: Node | null | undefined,
  onFragment: (value: string, fragmentNode: Node) => void,
  objectKeys = false,
  resolveIdentifier?: (identifier: ESTree.IdentifierReference) => Node | null,
): void {
  if (node == null) return;
  switch (node.type) {
    case "Literal":
      if (typeof node.value === "string") onFragment(node.value, node);
      break;
    case "Identifier": {
      const resolved = resolveIdentifier?.(node as ESTree.IdentifierReference);
      if (resolved != null) visitClassExpression(resolved, onFragment, objectKeys, resolveIdentifier);
      break;
    }
    case "TemplateLiteral":
      visitTemplateLiteral(node, onFragment, objectKeys, resolveIdentifier);
      break;
    case "ArrayExpression":
      for (const element of node.elements) {
        if (element !== null && element.type !== "SpreadElement") {
          visitClassExpression(element, onFragment, objectKeys, resolveIdentifier);
        }
      }
      break;
    case "ObjectExpression":
      visitClassObject(node, onFragment, objectKeys, resolveIdentifier);
      break;
    case "ConditionalExpression":
      visitClassExpression(node.consequent, onFragment, objectKeys, resolveIdentifier);
      visitClassExpression(node.alternate, onFragment, objectKeys, resolveIdentifier);
      break;
    case "LogicalExpression":
      visitClassExpression(node.right, onFragment, objectKeys, resolveIdentifier);
      break;
    case "JSXExpressionContainer":
      if (node.expression.type !== "JSXEmptyExpression") {
        visitClassExpression(node.expression, onFragment, objectKeys, resolveIdentifier);
      }
      break;
    case "TSAsExpression":
    case "TSSatisfiesExpression":
    case "TSNonNullExpression":
    case "ChainExpression":
      visitClassExpression(node.expression, onFragment, objectKeys, resolveIdentifier);
      break;
    default:
      break;
  }
}

/** Visit className string fragments passed to `cn`, `clsx`, `cva`, `tv`, etc. */
export function visitClassCompositorArgs(
  node: ESTree.CallExpression,
  onFragment: (value: string, fragmentNode: Node) => void,
  resolveIdentifier?: (identifier: ESTree.IdentifierReference) => Node | null,
): void {
  if (!isClassCompositorCall(node)) return;
  const objectKeys = !isVariantBuilderCall(node);
  for (const argument of node.arguments) {
    if (argument.type !== "SpreadElement") {
      visitClassExpression(argument, onFragment, objectKeys, resolveIdentifier);
    }
  }
}

/** Follow stable local bindings passed to className or class compositors without cycling. */
export function resolveLocalClassConst(
  identifier: ESTree.IdentifierReference,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node>,
): Node | null {
  const value = localValue(sourceCode, identifier);
  if (value === null || seen.has(value)) return null;
  seen.add(value);
  return value;
}

/** Read the static string name of an ObjectExpression property key, if statically known. */
export function staticPropertyKey(key: ObjectPropertyNode["key"], computed: boolean): string | null {
  if (!computed && key.type === "Identifier") return key.name;
  if (key.type === "Literal" && typeof key.value === "string") return key.value;
  return null;
}

function visitTemplateLiteral(
  node: ESTree.TemplateLiteral,
  onFragment: (value: string, fragmentNode: Node) => void,
  objectKeys: boolean,
  resolveIdentifier?: (identifier: ESTree.IdentifierReference) => Node | null,
): void {
  for (const quasi of node.quasis) {
    onFragment(quasi.value.cooked ?? "", quasi);
  }
  node.expressions.forEach((expression, index) => {
    const before = node.quasis[index]?.value.cooked ?? "";
    const after = node.quasis[index + 1]?.value.cooked ?? "";
    const boundedBefore = /\s$/u.test(before) || (index === 0 && before === "");
    const boundedAfter = /^\s/u.test(after) || (index + 1 === node.quasis.length - 1 && after === "");
    if (
      boundedBefore &&
      boundedAfter &&
      (expression.type === "ConditionalExpression" ||
        expression.type === "LogicalExpression" ||
        (resolveIdentifier !== undefined && expression.type === "Identifier"))
    ) {
      visitClassExpression(expression, onFragment, objectKeys, resolveIdentifier);
    }
  });
}

function visitClassObject(
  node: ESTree.ObjectExpression,
  onFragment: (value: string, fragmentNode: Node) => void,
  objectKeys: boolean,
  resolveIdentifier?: (identifier: ESTree.IdentifierReference) => Node | null,
): void {
  for (const property of node.properties) {
    if (property.type !== "Property") continue;
    if (objectKeys) {
      if (
        property.value.type === "Literal" &&
        isFalsyLiteralValue(property.value.value) &&
        !("regex" in property.value)
      ) {
        continue;
      }
      if (!property.computed && property.key.type === "Literal") {
        visitClassExpression(property.key, onFragment, false, resolveIdentifier);
      } else if (property.computed && resolveIdentifier !== undefined && property.key.type === "Identifier") {
        visitClassExpression(property.key, onFragment, false, resolveIdentifier);
      }
      continue;
    }
    const keyName = staticPropertyKey(property.key, property.computed);
    if (keyName === "defaultVariants") continue;
    visitClassExpression(property.value, onFragment, false, resolveIdentifier);
  }
}

export function isFalsyLiteralValue(
  value: string | number | bigint | boolean | RegExp | null | undefined,
): boolean {
  return (
    value === false ||
    value == null ||
    value === "" ||
    value === 0 ||
    value === 0n
  );
}
