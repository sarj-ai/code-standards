/**
 * @fileoverview jsx-accessibility — scope-aware JSX names and accessible content are shared across rules.
 *
 * Port of the 18.x `_jsx-accessibility.ts` helper. Oxlint leaves an absent
 * `JSXAttribute.value` as `null` like TS-ESTree; `== null` also accepts
 * `undefined`.
 */

import type { RuleOptionsSchema } from "@oxlint/plugins";

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { unwrapExpression } from "./ast.js";
import { importSpecifierName } from "./import-specifier-name.js";
import { findVariable } from "./static-string.js";

export interface ComponentImport {
  readonly module: string;
  readonly export: string;
}

type JSONSchema4 = Exclude<RuleOptionsSchema, false | unknown[]>;

export const COMPONENT_IMPORT_SCHEMA: Readonly<JSONSchema4> = {
  type: "array",
  items: {
    type: "object",
    properties: {
      module: { type: "string", minLength: 1 },
      export: { type: "string", minLength: 1 },
    },
    required: ["module", "export"],
    additionalProperties: false,
  },
};

export function importedComponent(
  name: ESTree.JSXElementName | Identifier,
  source: SourceCode,
): ComponentImport | null {
  const local =
    name.type === "JSXIdentifier" || name.type === "Identifier"
      ? name
      : name.type === "JSXMemberExpression" && name.object.type === "JSXIdentifier"
        ? name.object
        : null;
  if (local === null) return null;
  const binding = findVariable(source.getScope(local), local.name);
  const definition = binding?.defs[0];
  const declaration = definition?.parent;
  if (
    definition?.type !== "ImportBinding" ||
    declaration?.type !== "ImportDeclaration" ||
    declaration.importKind === "type"
  )
    return null;
  const specifier = definition.node;
  if (
    specifier.type === "ImportSpecifier" &&
    (name.type === "JSXIdentifier" || name.type === "Identifier") &&
    specifier.importKind !== "type"
  ) {
    return {
      module: declaration.source.value,
      export: importSpecifierName(specifier),
    };
  }
  if (
    specifier.type === "ImportDefaultSpecifier" &&
    (name.type === "JSXIdentifier" || name.type === "Identifier")
  ) {
    return { module: declaration.source.value, export: "default" };
  }
  if (specifier.type === "ImportNamespaceSpecifier" && name.type === "JSXMemberExpression") {
    return { module: declaration.source.value, export: name.property.name };
  }
  return null;
}

/** The tag of a native element or of its `motion` version; null for any other component. */
export function tagOf({ openingElement: { name } }: ESTree.JSXElement): string | null {
  if (name.type === "JSXIdentifier") return /^[a-z]/u.test(name.name) ? name.name : null;
  return name.type === "JSXMemberExpression" && name.object.type === "JSXIdentifier" && /^(?:motion|m)$/u.test(name.object.name) ? name.property.name : null;
}

export function hasSpread({ openingElement }: ESTree.JSXElement): boolean {
  return openingElement.attributes.some((entry) => entry.type === "JSXSpreadAttribute");
}

export function staticText(node: Node): string | null {
  node = unwrapExpression(node);
  if (node.type === "Literal") {
    if (typeof node.value === "string" || typeof node.value === "number") return String(node.value);
    if (node.value === null || typeof node.value === "boolean") return "";
  }
  if (node.type === "TemplateLiteral" && node.expressions.length === 0) return node.quasis[0]?.value.cooked ?? null;
  if (node.type === "JSXExpressionContainer") return staticText(node.expression);
  if (node.type === "JSXEmptyExpression") return "";
  return null;
}

/** The last attribute that can set this name: the attribute itself or a spread. */
function effectiveAttribute(node: ESTree.JSXOpeningElement, name: string): ESTree.JSXAttributeItem | undefined {
  return node.attributes.findLast(
    (entry) =>
      entry.type === "JSXSpreadAttribute" ||
      (entry.name.type === "JSXIdentifier" && entry.name.name === name),
  );
}

export function attributeText(node: ESTree.JSXOpeningElement, name: string): string | null {
  const attribute = effectiveAttribute(node, name);
  if (attribute === undefined) return "";
  if (attribute.type === "JSXSpreadAttribute") return null;
  if (
    attribute.value?.type === "JSXExpressionContainer" &&
    attribute.value.expression.type === "Literal" &&
    typeof attribute.value.expression.value === "boolean"
  ) {
    return String(attribute.value.expression.value);
  }
  return attribute.value == null ? "" : staticText(attribute.value);
}

export function isHidden(node: ESTree.JSXOpeningElement, source: SourceCode): boolean {
  const ariaHidden = effectiveAttribute(node, "aria-hidden");
  // JSX passes a bare attribute as `true`.
  if (ariaHidden?.type === "JSXAttribute" && ariaHidden.value == null || attributeText(node, "aria-hidden") === "true") return true;
  const hidden = effectiveAttribute(node, "hidden");
  if (hidden?.type !== "JSXAttribute") return false;
  if (hidden.value == null) return true;
  if (hidden.value.type === "JSXExpressionContainer") {
    const value = hidden.value.expression;
    if (value.type === "Identifier" && value.name === "undefined") {
      const binding = findVariable(source.getScope(value), value.name);
      if (binding === null || binding.defs.length === 0) return false;
    }
    if (value.type === "UnaryExpression" && value.operator === "void" &&
      value.argument.type === "Literal" && value.argument.value === 0) return false;
  }
  if (hidden.value.type === "JSXExpressionContainer" && hidden.value.expression.type === "Literal")
    return hidden.value.expression.value !== false && hidden.value.expression.value !== null;
  return true;
}

export type NameStatus = "named" | "empty" | "unknown";

export function attributeNameStatus(
  node: ESTree.JSXOpeningElement,
  attributes: readonly string[] = ["aria-label", "aria-labelledby", "title", "children"],
): NameStatus {
  let status: NameStatus = "empty";
  for (const name of attributes) {
    const value = attributeText(node, name);
    if (value === null) status = "unknown";
    else if (value.trim() !== "") return "named";
  }
  return status;
}

export function childrenNameStatus(
  children: readonly ESTree.JSXChild[],
  source: SourceCode,
  iconModules: readonly string[],
): NameStatus {
  return combinedNameStatus(children, source, new Set(iconModules));
}

function combinedNameStatus(
  children: readonly Node[],
  source: SourceCode,
  iconModules: ReadonlySet<string>,
): NameStatus {
  const states = children.map((child) => childNameStatus(child, source, iconModules));
  if (states.includes("named")) return "named";
  return states.includes("unknown") ? "unknown" : "empty";
}

function childNameStatus(child: Node, source: SourceCode, iconModules: ReadonlySet<string>): NameStatus {
  if (child.type === "JSXText") return child.value.trim() === "" ? "empty" : "named";
  if (child.type === "JSXExpressionContainer") return childNameStatus(child.expression, source, iconModules);
  const text = staticText(child);
  if (text !== null) return textNameStatus(text);
  child = unwrapExpression(child);
  // Both rendered states must agree; a mixed conditional stays unknown.
  if (child.type === "ConditionalExpression") {
    const consequent = childNameStatus(child.consequent, source, iconModules);
    return consequent === childNameStatus(child.alternate, source, iconModules) ? consequent : "unknown";
  }
  if (child.type === "JSXFragment") return combinedNameStatus(child.children, source, iconModules);
  if (child.type !== "JSXElement") return "unknown";
  const opening = child.openingElement;
  if (isHidden(opening, source)) return "empty";
  const imported = importedComponent(opening.name, source);
  const intrinsic = opening.name.type === "JSXIdentifier" && /^[a-z]/u.test(opening.name.name);
  if (!intrinsic && (imported === null || !iconModules.has(imported.module))) return "unknown";
  const named = attributeNameStatus(opening);
  if (named !== "empty") return named;
  if (opening.name.type === "JSXIdentifier" && opening.name.name === "img") {
    const alt = attributeText(opening, "alt");
    return textNameStatus(alt);
  }
  return combinedNameStatus(child.children, source, iconModules);
}

export function isPassedAsProp(node: ESTree.JSXElement, source: SourceCode): boolean {
  for (const ancestor of ancestors(node, source).toReversed()) {
    if (ancestor.type === "JSXAttribute") return true;
    if (ancestor.type === "JSXElement" || ancestor.type === "JSXFragment") return false;
  }
  return false;
}

export function hasHiddenAncestor(node: ESTree.JSXElement, source: SourceCode): boolean {
  return ancestors(node, source).some((ancestor) => ancestor.type === "JSXElement" && isHidden(ancestor.openingElement, source));
}

/** Oxlint types `getAncestors` with its bare `Node`; the elements are ESTree nodes. */
function ancestors(node: ESTree.JSXElement, source: SourceCode): Node[] {
  return source.getAncestors(node) as Node[];
}

function textNameStatus(text: string | null): NameStatus {
  if (text === null) return "unknown";
  return text.trim() === "" ? "empty" : "named";
}
