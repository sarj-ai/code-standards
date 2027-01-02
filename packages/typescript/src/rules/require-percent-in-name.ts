/** @fileoverview require-percent-in-name — Say in the name of a rate or a share that it counts percent. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { isFunction, parentOf } from "../utils/ast.js";
import { splitIdentifier } from "../utils/comments.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPercentage } from "../utils/is-percentage.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { unitStatement } from "../utils/unit-statement.js";

const NAME = "require-percent-in-name";
/** Names that code uses for a fraction from 0 to 1 as well as for a percentage. */
const FRACTIONS: ReadonlySet<string> = new Set([
  "accuracy", "completeness", "confidence", "coverage", "fraction", "likelihood", "occupancy", "portion", "probability", "progress",
  "proportion", "rate", "ratio", "share", "utilisation", "utilization",
]);
const OTHER_MEANING: ReadonlySet<string> = new Set([
  // The unit is there.
  "pct", "perc", "percent", "percentage", "hundredths", "bps",
  // An amount of money per unit of something, which the same factor turns into cents.
  "annual", "cents", "daily", "day", "exchange", "fx", "halalas", "hour", "hourly", "month", "monthly", "nightly", "per", "sample",
  "unit", "wage", "week", "weekly", "year", "yearly",
]);
const SNAKE_CASE = /[a-z\d]_[a-z\d]/u;
const statesPercent = unitStatement(/(?<![\d٠-٩]\s?)[%٪]|100\s?%|\bpct\b|percent|\b[01]\s?(?:-|–|to|\.{2,3})\s?100\b|\bout of 100\b/iu);

function hidesPercent(name: string): boolean {
  const words = splitIdentifier(name);
  const last = words.at(-1) === "of" ? words.at(-2) : words.at(-1);
  return FRACTIONS.has(last ?? "") && !words.some((word) => OTHER_MEANING.has(word));
}

// `rateOf` becomes `ratePercentOf`.
function withPercent(name: string): string {
  const [of = ""] = /_?of$/iu.exec(name) ?? [];
  const percent = name === name.toUpperCase() ? "_PERCENT" : SNAKE_CASE.test(name) ? "_percent" : "Percent";
  return `${name.slice(0, name.length - of.length)}${percent}${of}`;
}

// A type such as `Percent` would say the unit.
function isPlainType(type: Node | null | undefined): boolean {
  if (type?.type === "TSUnionType") return type.types.every(isPlainType);
  if (type?.type === "TSTypeReference" && type.typeName.type === "Identifier" && type.typeName.name === "Promise") {
    return isPlainType(type.typeArguments?.params[0]);
  }
  return type == null || ["TSNullKeyword", "TSNumberKeyword", "TSStringKeyword", "TSUndefinedKeyword"].includes(type.type);
}

// Whether every use of the variable prints a percent sign after it, as in `${share}%`.
function isPrintedAsPercent(variable: Identifier, declarator: Node, source: SourceCode): boolean {
  if (parentOf(parentOf(declarator) ?? declarator)?.type === "ExportNamedDeclaration") return false;
  const reads = source.getDeclaredVariables(declarator).find(({ name }) => name === variable.name)?.references.filter((reference) => reference.isRead()) ?? [];
  return reads.length > 0 && reads.every(({ identifier }) => isBeforePercentSign(identifier, source));
}

function isBeforePercentSign(read: Node, source: SourceCode): boolean {
  let value = read;
  let parent = parentOf(value);
  // `Math.round(share)` and `share.toFixed(1)`.
  while (parent?.type === "CallExpression" || parent?.type === "MemberExpression") {
    value = parent;
    parent = parentOf(value);
  }
  if (parent?.type === "BinaryExpression") return parent.operator === "+" && parent.left === value && /^["'`][%٪]/u.test(source.getText(parent.right));
  return ["JSXExpressionContainer", "TemplateLiteral"].includes(parent?.type ?? "") &&
    /^\}\s*[%٪]/u.test(source.text.slice(value.range[1]).trimStart());
}

// The name under which a file calls the function.
function functionName(fn: ESTree.Function | ESTree.ArrowFunctionExpression): Node | null {
  if ("id" in fn && fn.id !== null) return fn.id;
  const owner = parentOf(fn);
  if (owner?.type === "VariableDeclarator" && owner.init === fn) return owner.id;
  return (owner?.type === "MethodDefinition" || owner?.type === "Property") && owner.value === fn && !owner.computed ? owner.key : null;
}

// Whether another program chose the key: it or a key beside it is in snake_case.
function isForeignKey(property: ESTree.ObjectProperty): boolean {
  const object = parentOf(property);
  return object?.type === "ObjectExpression" &&
    object.properties.some((sibling) => sibling.type === "Property" && SNAKE_CASE.test(getPropertyName(sibling) ?? ""));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Say in the name of a rate or a share that it counts percent.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      namePercent: "`{{name}}` holds a percentage such as 90, but the name also fits a fraction such as 0.9. Say which it is: `{{example}}`. If other programs already use this key, keep it and write the range in a comment.",
    },
  },
  createOnce(context) {
    /** A function with several results is checked until one of them is a percentage. */
    const checked = new WeakSet<Node>();

    function check(name: Node, owner: Node, value: Node): void {
      if (name.type !== "Identifier" || !hidesPercent(name.name) || checked.has(name) || !isPercentage(value, context.sourceCode)) return;
      checked.add(name);
      if (statesPercent(owner, name.name, context.sourceCode) || statesPercent(value, name.name, context.sourceCode)) return;
      context.report({ node: name, messageId: "namePercent", data: { name: name.name, example: withPercent(name.name) } });
    }

    function checkResult(fn: ESTree.Function | ESTree.ArrowFunctionExpression, result: Node): void {
      const name = functionName(fn);
      // The name stands for the head of the function: a percent sign somewhere in its body may be about anything.
      if (name !== null && isPlainType(fn.returnType?.typeAnnotation)) check(name, name, result);
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return isGeneratedFile(file, context.sourceCode.text) || isTestFile(file, ["fixtureTree"]) ? false : undefined;
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const { id, init } = node;
        if (init === null || id.type !== "Identifier" || !isPlainType(id.typeAnnotation?.typeAnnotation) ||
          isPrintedAsPercent(id, node, context.sourceCode)) return;
        check(id, node, init);
      },
      Property(node: ESTree.ObjectProperty): void {
        if (node.computed || isFunction(node.value) || isForeignKey(node)) return;
        check(node.key, node, node.value);
      },
      ReturnStatement(node: ESTree.ReturnStatement): void {
        const fn = enclosingFunction(node);
        if (fn !== null && node.argument !== null) checkResult(fn, node.argument);
      },
      ArrowFunctionExpression(node: ESTree.ArrowFunctionExpression): void {
        if (node.body.type !== "BlockStatement") checkResult(node, node.body);
      },
    };
  },
});
