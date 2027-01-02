/**
 * @fileoverview tailwind — shared className-position helpers, so the Tailwind rules visit string literals, template quasis, and class compositors alike.
 */

import type { ESTree, Node, ObjectPropertyNode, SourceCode } from "../types.js";
import { unwrapExpression } from "./ast.js";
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

interface ClassVisitContext {
  readonly onFragment: (value: string, fragmentNode: Node) => void;
  readonly resolveIdentifier: ((identifier: ESTree.IdentifierReference) => Node | null) | undefined;
  readonly active: Set<Node>;
}

/** Visit every static className string fragment inside a className expression, leaving nested calls to the CallExpression visitor. */
export function visitClassExpression(
  node: Node | null | undefined,
  onFragment: (value: string, fragmentNode: Node) => void,
  objectKeys = false,
  resolveIdentifier?: (identifier: ESTree.IdentifierReference) => Node | null,
): void {
  visitClassNode(node, objectKeys, { onFragment, resolveIdentifier, active: new Set() });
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
): Node | null {
  return localValue(sourceCode, identifier);
}

/** Read the static string name of an ObjectExpression property key, if statically known. */
export function staticPropertyKey(key: ObjectPropertyNode["key"], computed: boolean): string | null {
  if (!computed && key.type === "Identifier") return key.name;
  if (key.type === "Literal" && typeof key.value === "string") return key.value;
  return null;
}

// Recursively visit className fragments while tracking active bindings to prevent cycles without blocking sibling reads.
function visitClassNode(node: Node | null | undefined, objectKeys: boolean, context: ClassVisitContext): void {
  if (node == null) return;
  switch (node.type) {
    case "Literal":
      if (typeof node.value === "string") context.onFragment(node.value, node);
      break;
    case "Identifier": {
      const resolved = context.resolveIdentifier?.(node as ESTree.IdentifierReference);
      if (resolved != null && !context.active.has(resolved)) {
        context.active.add(resolved);
        visitClassNode(resolved, objectKeys, context);
        context.active.delete(resolved);
      }
      break;
    }
    case "MemberExpression":
      visitClassMember(node, objectKeys, context);
      break;
    case "TemplateLiteral":
      visitTemplateLiteral(node, objectKeys, context);
      break;
    case "ArrayExpression":
      for (const element of node.elements) {
        if (element !== null && element.type !== "SpreadElement") {
          visitClassNode(element, objectKeys, context);
        }
      }
      break;
    case "ObjectExpression":
      visitClassObject(node, objectKeys, context);
      break;
    case "ConditionalExpression":
      visitClassNode(node.consequent, objectKeys, context);
      visitClassNode(node.alternate, objectKeys, context);
      break;
    case "LogicalExpression":
      visitClassNode(node.right, objectKeys, context);
      break;
    case "JSXExpressionContainer":
      if (node.expression.type !== "JSXEmptyExpression") {
        visitClassNode(node.expression, objectKeys, context);
      }
      break;
    case "TSAsExpression":
    case "TSSatisfiesExpression":
    case "TSNonNullExpression":
    case "ChainExpression":
      visitClassNode(node.expression, objectKeys, context);
      break;
    default:
      break;
  }
}

function visitTemplateLiteral(
  node: ESTree.TemplateLiteral,
  objectKeys: boolean,
  context: ClassVisitContext,
): void {
  for (const quasi of node.quasis) {
    context.onFragment(quasi.value.cooked ?? "", quasi);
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
        (context.resolveIdentifier !== undefined &&
          (expression.type === "Identifier" || expression.type === "MemberExpression")))
    ) {
      visitClassNode(expression, objectKeys, context);
    }
  });
}

function visitClassObject(
  node: ESTree.ObjectExpression,
  objectKeys: boolean,
  context: ClassVisitContext,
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
        visitClassNode(property.key, false, context);
      } else if (property.computed && context.resolveIdentifier !== undefined && property.key.type === "Identifier") {
        visitClassNode(property.key, false, context);
      }
      continue;
    }
    const keyName = staticPropertyKey(property.key, property.computed);
    if (keyName === "defaultVariants") continue;
    visitClassNode(property.value, false, context);
  }
}

// Visit candidate property values produced by a non-optional member access on local const class maps.
function visitClassMember(
  node: ESTree.MemberExpression,
  objectKeys: boolean,
  context: ClassVisitContext,
): void {
  if (context.resolveIdentifier === undefined || node.optional || context.active.has(node)) return;
  context.active.add(node);
  for (const value of resolveMemberValues(node, context.resolveIdentifier, context.active)) {
    visitClassNode(value, objectKeys, context);
  }
  context.active.delete(node);
}

// Resolve candidate property values from a non-optional member access on local const objects.
function resolveMemberValues(
  node: ESTree.MemberExpression,
  resolveIdentifier: (identifier: ESTree.IdentifierReference) => Node | null,
  active: Set<Node>,
): readonly Node[] {
  if (node.optional) return [];
  const staticKey = staticMemberKey(node);
  if (!node.computed && staticKey === null) return [];
  const objects = resolveMemberObjects(node.object, resolveIdentifier, active);
  if (objects.length === 0) return [];
  const values: Node[] = [];
  const seen = new Set<Node>();
  for (const object of objects) {
    if (staticKey !== null) {
      const matched = staticObjectPropertyValue(object, staticKey);
      if (matched !== null && !seen.has(matched)) {
        seen.add(matched);
        values.push(matched);
      }
    } else {
      for (const property of object.properties) {
        if (property.type === "Property" && property.kind === "init" && !property.method && !seen.has(property.value)) {
          seen.add(property.value);
          values.push(property.value);
        }
      }
    }
  }
  return values;
}

// Extract the statically known property name from a non-optional MemberExpression.
function staticMemberKey(node: ESTree.MemberExpression): string | null {
  if (!node.computed) return node.property.type === "Identifier" ? node.property.name : null;
  if (
    node.property.type === "Literal" &&
    (typeof node.property.value === "string" || typeof node.property.value === "number")
  ) {
    return String(node.property.value);
  }
  if (node.property.type === "TemplateLiteral" && node.property.expressions.length === 0) {
    return node.property.quasis[0]?.value.cooked ?? null;
  }
  return null;
}

// Resolve the object side of a member access to candidate ObjectExpressions without cycling.
function resolveMemberObjects(
  node: Node,
  resolveIdentifier: (identifier: ESTree.IdentifierReference) => Node | null,
  active: Set<Node>,
): readonly ESTree.ObjectExpression[] {
  const results: ESTree.ObjectExpression[] = [];
  const seenObjects = new Set<ESTree.ObjectExpression>();
  const collect = (target: Node): void => {
    const unwrapped = unwrapExpression(target);
    switch (unwrapped.type) {
      case "ObjectExpression":
        if (!seenObjects.has(unwrapped)) {
          seenObjects.add(unwrapped);
          results.push(unwrapped);
        }
        break;
      case "Identifier": {
        const resolved = resolveIdentifier(unwrapped as ESTree.IdentifierReference);
        if (resolved !== null && !active.has(resolved)) {
          active.add(resolved);
          collect(resolved);
          active.delete(resolved);
        }
        break;
      }
      case "MemberExpression":
        if (!unwrapped.optional && !active.has(unwrapped)) {
          active.add(unwrapped);
          for (const value of resolveMemberValues(unwrapped, resolveIdentifier, active)) {
            collect(value);
          }
          active.delete(unwrapped);
        }
        break;
      case "ConditionalExpression":
        collect(unwrapped.consequent);
        collect(unwrapped.alternate);
        break;
      default:
        break;
    }
  };
  collect(node);
  return results;
}

// Find the last statically matching `init` property value on an object, bailing out on a later spread or dynamic key.
function staticObjectPropertyValue(object: ESTree.ObjectExpression, keyName: string): Node | null {
  for (let index = object.properties.length - 1; index >= 0; index -= 1) {
    const property = object.properties[index];
    if (property === undefined || property.type === "SpreadElement") return null;
    const propKey = objectPropertyKey(property);
    if (propKey === null) return null;
    if (propKey === keyName) {
      return property.kind === "init" && !property.method ? property.value : null;
    }
  }
  return null;
}

// Read a static property key name, including numeric literal keys so they are not treated as dynamic.
function objectPropertyKey(property: ObjectPropertyNode): string | null {
  const key = staticPropertyKey(property.key, property.computed);
  if (key !== null) return key;
  if (property.key.type === "Literal" && typeof property.key.value === "number") {
    return String(property.key.value);
  }
  return null;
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
