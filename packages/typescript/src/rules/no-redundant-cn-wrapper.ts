/**
 * @fileoverview no-redundant-cn-wrapper — report single-string `cn`/`clsx` wrappers, empty-alternate ternaries inside them, and redundant boolean JSX prop ternaries.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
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
const BOOLEAN_NAME_RE = /^(?:are|can|did|has|is|should|was|will)[A-Z]/u;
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
const MERGING_CALLEES: ReadonlySet<string> = new Set(["cn", "cx", "twMerge"]);

function isBoolean(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  const value = unwrapExpression(node);
  switch (value.type) {
    case "BinaryExpression":
      return COMPARISON_RE.test(value.operator);
    case "UnaryExpression":
      return value.operator === "!";
    case "LogicalExpression":
      return isBoolean(value.left, sourceCode) && isBoolean(value.right, sourceCode);
    case "Identifier":
      return declaredBoolean(value, sourceCode) ?? BOOLEAN_NAME_RE.test(value.name);
    default:
      return false;
  }
}

/** Whether the declaration makes the value a plain boolean, or null when it says nothing. */
function declaredBoolean(identifier: Node & { type: "Identifier" }, sourceCode: Readonly<SourceCode>): boolean | null {
  const definition = findVariable(sourceCode.getScope(identifier), identifier.name)?.defs[0];
  const name = definition?.name;
  if (name?.type !== "Identifier") return null;
  const annotation = "typeAnnotation" in name ? name.typeAnnotation : null;
  if (annotation != null) return annotation.typeAnnotation.type === "TSBooleanKeyword";
  if (definition?.node.type === "VariableDeclarator" && isBooleanState(definition.node, name)) return true;
  const target = parentOf(name);
  const hasDefault = target?.type === "AssignmentPattern" && target.left === name;
  const property = hasDefault ? parentOf(target) : target;
  const pattern = property === null ? null : parentOf(property);
  if (property?.type !== "Property" || property.computed || property.key.type !== "Identifier" || pattern?.type !== "ObjectPattern") {
    return null;
  }
  const { key } = property;
  const member = typeMembers(pattern.typeAnnotation?.typeAnnotation, sourceCode)?.find((candidate) =>
    candidate.type === "TSPropertySignature" && candidate.key.type === "Identifier" && candidate.key.name === key.name);
  if (member?.type !== "TSPropertySignature") return null;
  return (hasDefault || !member.optional) && member.typeAnnotation?.typeAnnotation.type === "TSBooleanKeyword";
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
function mayMergeClasses(callee: string, argument: Node): boolean {
  if (!MERGING_CALLEES.has(callee)) return false;
  const text = argument.type === "Literal" ? argument.value : argument.type === "TemplateLiteral" ? argument.quasis[0]?.value.cooked : null;
  if (typeof text !== "string") return true;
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
            ...(keepsText && !mayMergeClasses(callee.name, onlyStatic) && {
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
          if (emptyAlternate) {
            const testText = formatWithParens(arg.test, context.sourceCode, NEEDS_LOGICAL_PARENS);
            const consequentText = formatWithParens(arg.consequent, context.sourceCode, NEEDS_LOGICAL_PARENS);
            context.report({
              node: arg,
              messageId: "redundantEmptyTernary",
              data: { callee: callee.name },
              ...(keepsText && { fix: (fixer) => fixer.replaceText(arg, `${testText} && ${consequentText}`) }),
            });
          } else {
            const negatedTest = negateConditionText(arg.test, context.sourceCode);
            const alternateText = formatWithParens(arg.alternate, context.sourceCode, NEEDS_LOGICAL_PARENS);
            if (negatedTest === null || !keepsText) {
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
          ...((alternate || isBoolean(expression.test, context.sourceCode)) &&
            context.sourceCode.getCommentsInside(containerExpr).length === 0 &&
            { fix: (fixer) => fixer.replaceText(containerExpr, replacement) }),
        });
      },
    };
  },
});
