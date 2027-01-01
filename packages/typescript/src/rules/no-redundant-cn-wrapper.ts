/**
 * @fileoverview no-redundant-cn-wrapper — report single-string `cn`/`clsx` wrappers, empty-alternate ternaries inside them, and redundant boolean JSX prop ternaries.
 */

import { twMerge } from "tailwind-merge";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { isErasedExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, isUnshadowedGlobal } from "../utils/static-string.js";
import { classTokens, tailwindBase, tailwindVariantPrefix } from "../utils/tailwind.js";
import { conflictGroupsFor } from "./no-redundant-or-conflicting-tailwind.js";

const NAME = "no-redundant-cn-wrapper";
const CLASS_MERGE_CALLEES: ReadonlySet<string> = new Set([
  "cn",
  "clsx",
  "cx",
  "twMerge",
  "classnames",
  "classNames",
]);
const NEEDS_LOGICAL_PARENS: ReadonlySet<string> = new Set([
  "AssignmentExpression",
  "ConditionalExpression",
  "LogicalExpression",
  "SequenceExpression",
  "YieldExpression",
]);
const NEEDS_UNARY_PARENS: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression",
  "AssignmentExpression",
  "AwaitExpression",
  "BinaryExpression",
  "ConditionalExpression",
  "LogicalExpression",
  "SequenceExpression",
  "TSAsExpression",
  "TSSatisfiesExpression",
  "YieldExpression",
]);

const INVERTED_EQUALITY: ReadonlyMap<string, string> = new Map([
  ["===", "!=="],
  ["!==", "==="],
  ["==", "!="],
  ["!=", "=="],
]);

function negateConditionText(node: Node, sourceCode: Readonly<SourceCode>): string | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "!") {
    return null;
  }
  if (unwrapped.type === "BinaryExpression") {
    const inverted = INVERTED_EQUALITY.get(unwrapped.operator);
    if (inverted !== undefined) {
      const left = formatWithParens(unwrapped.left, sourceCode, NEEDS_UNARY_PARENS);
      const right = formatWithParens(unwrapped.right, sourceCode, NEEDS_UNARY_PARENS);
      return `${left} ${inverted} ${right}`;
    }
  }
  return `!${formatWithParens(node, sourceCode, NEEDS_UNARY_PARENS)}`;
}

const COMPARISON_RE = /^(?:[!=]==?|[<>]=?|in|instanceof)$/u;
const NUMERIC_UTILITY_RE = /^([a-z][a-z-]*-)(?:\d|\[|px$|auto$|full$)/u;
const COLOR_ROOT_RE = /^(text-|bg-)[a-z]/u;
const BARE_UTILITY_RE = /^(?:border|blur|outline|ring|shadow)$/u;
/** A later `p-4` also replaces an earlier `px-2`. */
const WIDER_GROUPS: readonly (readonly [RegExp, string])[] = [
  [/^-?p[xytrblse]-/u, "padding"],
  [/^-?m[xytrblse]-/u, "margin"],
  [/^[hw]-/u, "size"],
  [/^-?(?:top|right|bottom|left|start|end|inset-[xy])-/u, "inset"],
];
const JOINING_CALLEES: ReadonlySet<string> = new Set(["clsx", "classnames", "classNames"]);
const JOINING_MODULE_RE = /^(?:clsx|classnames)(?:\/|$)/u;

/** `optional` also covers null and undefined, which a class list drops but a prop does not. */
type BooleanProof = "boolean" | "optional" | null;

function booleanProof(
  value: Node,
  sourceCode: Readonly<SourceCode>,
  proofs: Map<Node, BooleanProof> = new Map(),
): BooleanProof {
  const known = proofs.get(value);
  if (known !== undefined) return known;
  // A value that refers to itself proves nothing.
  proofs.set(value, null);
  const proof = expressionProof(value, sourceCode, proofs);
  proofs.set(value, proof);
  return proof;
}

function expressionProof(
  value: Node,
  sourceCode: Readonly<SourceCode>,
  proofs: Map<Node, BooleanProof>,
): BooleanProof {
  switch (value.type) {
    case "Literal":
      return typeof value.value === "boolean" ? "boolean" : null;
    case "BinaryExpression":
      return COMPARISON_RE.test(value.operator) ? "boolean" : null;
    case "UnaryExpression":
      return value.operator === "!" ? "boolean" : null;
    case "CallExpression":
      return value.callee.type === "Identifier" && value.callee.name === "Boolean" && isUnshadowedGlobal(sourceCode, value.callee)
        ? "boolean"
        : null;
    case "LogicalExpression": {
      const left = booleanProof(value.left, sourceCode, proofs);
      const right = booleanProof(value.right, sourceCode, proofs);
      if (left === null || right === null) return null;
      if (left === "boolean" && right === "boolean") return "boolean";
      return value.operator === "??" ? right : "optional";
    }
    case "Identifier":
      return declaredBoolean(value, sourceCode, proofs);
    default:
      return null;
  }
}

/** What the declaration proves about the value, or null when it proves nothing. */
function declaredBoolean(
  identifier: Node & { type: "Identifier" },
  sourceCode: Readonly<SourceCode>,
  proofs: Map<Node, BooleanProof>,
): BooleanProof {
  const definition = findVariable(sourceCode.getScope(identifier), identifier.name)?.defs[0];
  const name = definition?.name;
  if (name?.type !== "Identifier") return null;
  const annotation = "typeAnnotation" in name ? name.typeAnnotation : null;
  if (annotation != null) return typeProof(annotation.typeAnnotation, "optional" in name && name.optional);
  if (definition?.node.type === "VariableDeclarator") {
    if (isBooleanState(definition.node, name)) return "boolean";
    if (definition.node.id === name) return constantProof(definition.node, sourceCode, proofs);
  }
  const target = parentOf(name);
  const withDefault = target?.type === "AssignmentPattern" && target.left === name ? target : null;
  const hasDefault = withDefault !== null && booleanProof(withDefault.right, sourceCode, proofs) === "boolean";
  const property = withDefault === null ? target : parentOf(withDefault);
  const pattern = property === null ? null : parentOf(property);
  if (property?.type !== "Property" || property.computed || property.key.type !== "Identifier" || pattern?.type !== "ObjectPattern") {
    return null;
  }
  const { key } = property;
  const member = typeMembers(pattern.typeAnnotation?.typeAnnotation, sourceCode)?.find((candidate) =>
    candidate.type === "TSPropertySignature" && candidate.key.type === "Identifier" && candidate.key.name === key.name);
  if (member?.type !== "TSPropertySignature") return null;
  return typeProof(member.typeAnnotation?.typeAnnotation, member.optional && !hasDefault);
}

function constantProof(
  declarator: ESTree.VariableDeclarator,
  sourceCode: Readonly<SourceCode>,
  proofs: Map<Node, BooleanProof>,
): BooleanProof {
  const declaration = parentOf(declarator);
  if (declarator.init === null || declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return null;
  return booleanProof(declarator.init, sourceCode, proofs);
}

function typeProof(type: Node | undefined, optional: boolean): BooleanProof {
  const parts = type?.type === "TSUnionType" ? type.types : [type];
  const kept = parts.filter((part) => part?.type !== "TSNullKeyword" && part?.type !== "TSUndefinedKeyword");
  if (kept.length !== 1 || kept[0]?.type !== "TSBooleanKeyword") return null;
  return optional || kept.length < parts.length ? "optional" : "boolean";
}

/** `const [open, setOpen] = useState(false)` */
function isBooleanState(declarator: ESTree.VariableDeclarator, name: Node): boolean {
  const init = declarator.init === null ? null : unwrapExpression(declarator.init);
  return declarator.id.type === "ArrayPattern" && declarator.id.elements[0] === name && init?.type === "CallExpression" &&
    init.callee.type === "Identifier" && init.callee.name === "useState" && init.typeArguments == null &&
    init.arguments[0]?.type === "Literal" && typeof init.arguments[0].value === "boolean";
}

function typeMembers(shape: Node | null | undefined, sourceCode: Readonly<SourceCode>): readonly Node[] | null {
  if (shape?.type === "TSTypeLiteral") return shape.members;
  if (shape?.type !== "TSTypeReference" || shape.typeName.type !== "Identifier") return null;
  const declaration = findVariable(sourceCode.getScope(shape), shape.typeName.name)?.defs[0]?.node;
  if (declaration?.type === "TSInterfaceDeclaration") return declaration.body.body;
  return declaration?.type === "TSTypeAliasDeclaration" && declaration.typeAnnotation.type === "TSTypeLiteral"
    ? declaration.typeAnnotation.members
    : null;
}

/** A helper from `classnames/bind`, a stylesheet or this file may return other text than it was given. */
function isPlainClassHelper(callee: Node & { type: "Identifier" }, sourceCode: Readonly<SourceCode>): boolean {
  const definition = findVariable(sourceCode.getScope(callee), callee.name)?.defs[0];
  if (definition === undefined) return true;
  return definition.parent?.type === "ImportDeclaration" &&
    !/(?:\/bind|\.(?:css|less|sass|scss))$/u.test(definition.parent.source.value);
}

/** `cn("px-2 px-4")` drops `px-2`; the plain string keeps both. */
function mayMergeClasses(
  callee: Node & { type: "Identifier" },
  argument: Node,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (onlyJoinsClasses(callee, sourceCode)) return false;
  const text = argument.type === "Literal" ? argument.value : argument.type === "TemplateLiteral" ? argument.quasis[0]?.value.cooked : null;
  if (typeof text !== "string" || twMerge(text) !== text) return true;
  const seen = new Set<string>();
  for (const token of classTokens(text)) {
    const variant = tailwindVariantPrefix(token);
    const groups = mergeGroups(token).map((group) => `${variant}|${group}`);
    if (groups.some((group) => seen.has(group))) return true;
    for (const group of groups) seen.add(group);
    const wider = WIDER_GROUPS.find(([narrow]) => narrow.test(tailwindBase(token)))?.[1];
    if (wider !== undefined) seen.add(`${variant}|${wider}`);
  }
  return false;
}

function onlyJoinsClasses(callee: Node & { type: "Identifier" }, sourceCode: Readonly<SourceCode>): boolean {
  const source = findVariable(sourceCode.getScope(callee), callee.name)?.defs[0]?.parent;
  return source?.type === "ImportDeclaration" ? JOINING_MODULE_RE.test(source.source.value) : JOINING_CALLEES.has(callee.name);
}

function mergeGroups(token: string): readonly string[] {
  const known = conflictGroupsFor(token);
  const base = tailwindBase(token).replace(/^-/u, "");
  const root = BARE_UTILITY_RE.test(base) ? `${base}-` : COLOR_ROOT_RE.exec(base)?.[1] ?? NUMERIC_UTILITY_RE.exec(base)?.[1];
  return [...known, `class ${base}`, ...(root === undefined || known.length > 0 ? [] : [root])];
}

function booleanLiteralValue(node: Node): boolean | null {
  return node.type === "Literal" && typeof node.value === "boolean" ? node.value : null;
}

function formatWithParens(node: Node, sourceCode: Readonly<SourceCode>, wrapTypes: ReadonlySet<string>): string {
  const text = sourceCode.getText(node);
  return wrapTypes.has(node.type) ? `(${text})` : text;
}

function jsxStringReplacement(call: ESTree.CallExpression, argument: Node, sourceCode: Readonly<SourceCode>): {
  readonly target: Node;
  readonly text: string;
} {
  const literalText = sourceCode.getText(argument);
  const parent = parentOf(call);
  if (
    parent?.type === "JSXExpressionContainer" &&
    parentOf(parent)?.type === "JSXAttribute" &&
    argument.type === "Literal" &&
    typeof argument.value === "string" &&
    !argument.value.includes("\n") &&
    !argument.value.includes("\r") &&
    !argument.value.includes('"') &&
    !argument.value.includes("&")
  ) {
    return { target: parent, text: `"${argument.value}"` };
  }
  return { target: call, text: literalText };
}

function singleStaticArgument(node: ESTree.CallExpression): Node | null {
  if (node.arguments.length !== 1) return null;
  const [only] = node.arguments;
  if (only === undefined || only.type === "SpreadElement") return null;
  const unwrapped = unwrapExpression(only);
  if (isStaticStringNode(unwrapped)) return unwrapped;
  if (unwrapped.type === "ArrayExpression" && unwrapped.elements.length === 1) {
    const [element] = unwrapped.elements;
    if (element != null && element.type !== "SpreadElement") {
      const inner = unwrapExpression(element);
      if (isStaticStringNode(inner)) return inner;
    }
  }
  return null;
}

function isStaticStringNode(node: Node): boolean {
  if (node.type === "Literal") return typeof node.value === "string";
  return node.type === "TemplateLiteral" && node.expressions.length === 0;
}

function collectClassArgCandidates(nodes: readonly (Node | null)[], out: ESTree.ConditionalExpression[]): void {
  for (const raw of nodes) {
    if (raw === null || raw.type === "SpreadElement") continue;
    const node = unwrapExpression(raw);
    if (node.type === "ArrayExpression") {
      collectClassArgCandidates(node.elements, out);
      continue;
    }
    if (node.type === "ConditionalExpression") {
      out.push(node);
      if (!isEmptyClassAlternate(node.consequent) && !isEmptyClassAlternate(node.alternate)) {
        collectClassArgCandidates([node.consequent, node.alternate], out);
      }
    }
  }
}

function isEmptyClassAlternate(node: Node): boolean {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Literal") {
    return unwrapped.value === "" || unwrapped.value === null || unwrapped.value === false;
  }
  if (unwrapped.type === "Identifier") return unwrapped.name === "undefined";
  return unwrapped.type === "TemplateLiteral" && unwrapped.expressions.length === 0 && unwrapped.quasis[0]?.value.cooked === "";
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Avoid redundant class-name wrappers and boolean prop ternaries.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      singleStaticClass:
        "Calling `{{callee}}` with a single static string literal adds unnecessary wrapper noise. Pass the string literal directly.",
      redundantEmptyTernary:
        "Use `&&` instead of a ternary with an empty or falsy branch inside `{{callee}}(...)`.",
      redundantBooleanProp:
        "Remove the redundant `? true : false` / `? false : true` ternary on JSX prop `{{prop}}`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier" || !CLASS_MERGE_CALLEES.has(callee.name)) return;
        const keepsText = isPlainClassHelper(callee, context.sourceCode) && context.sourceCode.getCommentsInside(node).length === 0;
        const onlyStatic = singleStaticArgument(node);
        if (onlyStatic !== null) {
          const replacement = jsxStringReplacement(node, onlyStatic, context.sourceCode);
          context.report({
            node,
            messageId: "singleStaticClass",
            data: { callee: callee.name },
            ...(keepsText && !mayMergeClasses(callee, onlyStatic, context.sourceCode) && {
              fix: (fixer) => fixer.replaceText(replacement.target, replacement.text),
            }),
          });
          return;
        }
        const ternaries: ESTree.ConditionalExpression[] = [];
        collectClassArgCandidates(node.arguments, ternaries);
        for (const arg of ternaries) {
          const emptyConsequent = isEmptyClassAlternate(arg.consequent);
          const emptyAlternate = isEmptyClassAlternate(arg.alternate);
          if (emptyConsequent === emptyAlternate) continue;
          const parent = parentOf(arg);
          const canFix = keepsText && parent !== null && !isErasedExpression(parent);
          if (emptyAlternate) {
            const testText = formatWithParens(arg.test, context.sourceCode, NEEDS_LOGICAL_PARENS);
            const consequentText = formatWithParens(arg.consequent, context.sourceCode, NEEDS_LOGICAL_PARENS);
            context.report({
              node: arg,
              messageId: "redundantEmptyTernary",
              data: { callee: callee.name },
              ...(canFix && booleanProof(arg.test, context.sourceCode) !== null && {
                fix: (fixer) => fixer.replaceText(arg, `${testText} && ${consequentText}`),
              }),
            });
          } else {
            const negatedTest = negateConditionText(arg.test, context.sourceCode);
            const alternateText = formatWithParens(arg.alternate, context.sourceCode, NEEDS_LOGICAL_PARENS);
            if (negatedTest === null || !canFix) {
              context.report({
                node: arg,
                messageId: "redundantEmptyTernary",
                data: { callee: callee.name },
              });
            } else {
              context.report({
                node: arg,
                messageId: "redundantEmptyTernary",
                data: { callee: callee.name },
                fix: (fixer) => fixer.replaceText(arg, `${negatedTest} && ${alternateText}`),
              });
            }
          }
        }
      },
      JSXAttribute(node: ESTree.JSXAttribute) {
        const value = node.value;
        if (node.name.type !== "JSXIdentifier" || value?.type !== "JSXExpressionContainer") return;
        const containerExpr = value.expression;
        if (containerExpr.type === "JSXEmptyExpression") return;
        const expression = unwrapExpression(containerExpr);
        if (expression.type !== "ConditionalExpression") return;
        const consequent = booleanLiteralValue(unwrapExpression(expression.consequent));
        const alternate = booleanLiteralValue(unwrapExpression(expression.alternate));
        if (consequent === null || alternate === null || consequent === alternate) return;
        const replacement = consequent
          ? context.sourceCode.getText(expression.test)
          : (negateConditionText(expression.test, context.sourceCode) ??
            `!${formatWithParens(expression.test, context.sourceCode, NEEDS_UNARY_PARENS)}`);
        context.report({
          node: expression,
          messageId: "redundantBooleanProp",
          data: { prop: node.name.name },
          ...((alternate || booleanProof(expression.test, context.sourceCode) === "boolean") &&
            expression === containerExpr &&
            context.sourceCode.getCommentsInside(containerExpr).length === 0 &&
            { fix: (fixer) => fixer.replaceText(containerExpr, replacement) }),
        });
      },
    };
  },
});
