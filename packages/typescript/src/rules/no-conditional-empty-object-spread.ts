/**
 * @fileoverview no-conditional-empty-object-spread — build conditional properties explicitly instead of spreading an empty-object branch.
 *
 * Port of the 18.x `no-conditional-empty-object-spread` rule. Same
 * algorithm; the generated-file gate runs in `before()`.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-conditional-empty-object-spread.test.ts
 */

import type { VisitorWithHooks } from "@oxlint/plugins";

import { defineRule, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-conditional-empty-object-spread";

function isEmptyObject(node: Node): boolean {
  return node.type === "ObjectExpression" && node.properties.length === 0;
}

const PATTERN_TYPES: ReadonlySet<string> = new Set([
  "ArrayPattern",
  "AssignmentPattern",
  "ObjectPattern",
  "Property",
  "RestElement",
]);
const FIXED_TYPE_RE = /\b(?:false|typeof)\b/u;

/** Whether the test can be either true or false. TypeScript gives `false && {}` the type `false`, which an object cannot spread. */
function canVary(test: Node, sourceCode: Readonly<SourceCode>, results: Map<Node, boolean> = new Map()): boolean {
  const value = unwrapExpression(test);
  const known = results.get(value);
  if (known !== undefined) return known;
  results.set(value, false);
  const result = expressionCanVary(value, sourceCode, results);
  results.set(value, result);
  return result;
}

function expressionCanVary(value: Node, sourceCode: Readonly<SourceCode>, results: Map<Node, boolean>): boolean {
  switch (value.type) {
    case "AwaitExpression":
    case "BinaryExpression":
      return true;
    case "CallExpression":
      return sourceCode.getText(value.callee) !== "Object.freeze";
    case "UnaryExpression":
      return value.operator === "!" && canVary(value.argument, sourceCode, results);
    case "LogicalExpression":
      return canVary(value.left, sourceCode, results) &&
        (value.operator === "??" || canVary(value.right, sourceCode, results));
    case "ChainExpression":
      return canVary(value.expression, sourceCode, results);
    case "MemberExpression":
      return canVary(value.object, sourceCode, results);
    case "Identifier":
      return bindingCanVary(value, sourceCode, results);
    default:
      return false;
  }
}

/** A parameter, a global, or a `const` computed from one. Anything else may be a constant with the type `false`. */
function bindingCanVary(
  identifier: Node & { type: "Identifier" },
  sourceCode: Readonly<SourceCode>,
  results: Map<Node, boolean>,
): boolean {
  const definition = findVariable(sourceCode.getScope(identifier), identifier.name)?.defs[0];
  if (definition === undefined) return true;
  if (definition.type === "Parameter") {
    const parameter = outermostPattern(definition.name);
    const annotation = annotationText(parameter, sourceCode);
    if (annotation === "" && parameter.type === "AssignmentPattern") return canVary(parameter.right, sourceCode, results);
    return !FIXED_TYPE_RE.test(annotation);
  }
  if (definition.node.type !== "VariableDeclarator" || definition.parent?.type !== "VariableDeclaration" ||
    definition.parent.kind !== "const") return false;
  const annotation = annotationText(definition.node.id, sourceCode);
  if (FIXED_TYPE_RE.test(annotation)) return false;
  // `declare const enabled: boolean` has a type and no value.
  return definition.node.init === null ? annotation !== "" : canVary(definition.node.init, sourceCode, results);
}

function outermostPattern(name: Node): Node {
  let pattern = name;
  for (let parent = parentOf(pattern); parent !== null && PATTERN_TYPES.has(parent.type); parent = parentOf(parent)) pattern = parent;
  return pattern;
}

function annotationText(pattern: Node, sourceCode: Readonly<SourceCode>): string {
  const target = pattern.type === "AssignmentPattern" ? pattern.left : pattern;
  if ((target.type !== "Identifier" && target.type !== "ObjectPattern" && target.type !== "ArrayPattern") || !("typeAnnotation" in target) || target.typeAnnotation == null) return "";
  const type = target.typeAnnotation.typeAnnotation;
  const declaration = type.type === "TSTypeReference" && type.typeName.type === "Identifier"
    ? findVariable(sourceCode.getScope(type), type.typeName.name)?.defs[0]?.node
    : undefined;
  return sourceCode.getText(declaration ?? type);
}

const COMPARISON_RE = /^(?:[!=]==?|[<>]=?|in|instanceof)$/u;
const SIMPLE_TYPES: ReadonlySet<string> = new Set(["CallExpression", "ChainExpression", "Identifier", "MemberExpression"]);

/** The test, or its opposite, as a boolean on the left of `&&`. */
function conditionText(test: Node, negated: boolean, sourceCode: Readonly<SourceCode>): string {
  const value = unwrapExpression(test);
  const text = sourceCode.getText(value);
  if (value.type === "UnaryExpression" && value.operator === "!") return conditionText(value.argument, !negated, sourceCode);
  if (negated && value.type === "BinaryExpression" && /^[!=]==?$/u.test(value.operator)) {
    const operator = sourceCode.getTokenAfter(value.left, (token) => token.value === value.operator);
    if (operator !== null) {
      const at = operator.range[0] - value.range[0];
      return `${text.slice(0, at)}${value.operator.startsWith("!") ? "=" : "!"}${text.slice(at + 1)}`;
    }
  }
  if (!negated && isBoolean(value)) return value.type === "LogicalExpression" && value.operator !== "&&" ? `(${text})` : text;
  // An assertion stays, because the value may not have another type that `&&` accepts.
  return `${negated ? "!" : "!!"}${SIMPLE_TYPES.has(test.type) ? text : `(${sourceCode.getText(test)})`}`;
}

function isBoolean(input: Node): boolean {
  const value = unwrapExpression(input);
  return value.type === "BinaryExpression" && COMPARISON_RE.test(value.operator) ||
    value.type === "UnaryExpression" && value.operator === "!" ||
    value.type === "LogicalExpression" && isBoolean(value.left) && isBoolean(value.right);
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Build conditional properties explicitly instead of spreading an empty-object branch.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      avoid:
        "Build conditional fields explicitly instead of spreading an empty object branch. Preserve omission and evaluation order.",
    },
  },
  createOnce(context): VisitorWithHooks {
    return {
      before(): boolean | void {
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
      },
      SpreadElement(node): void {
        const conditional = node.argument;
        if (parentOf(node)?.type !== "ObjectExpression" || conditional.type !== "ConditionalExpression") return;
        const emptyConsequent = isEmptyObject(conditional.consequent);
        if (!emptyConsequent && !isEmptyObject(conditional.alternate)) return;
        const { sourceCode } = context;
        const populated = emptyConsequent ? conditional.alternate : conditional.consequent;
        const canFix = populated.type === "ObjectExpression" && populated.properties.length > 0 &&
          sourceCode.getCommentsInside(conditional).length === 0 && canVary(conditional.test, sourceCode);
        context.report({
          node,
          messageId: "avoid",
          ...(canFix && {
            fix: (fixer) => fixer.replaceText(conditional,
              `${conditionText(conditional.test, emptyConsequent, sourceCode)} && ${sourceCode.getText(populated)}`),
          }),
        });
      },
    };
  },
});
