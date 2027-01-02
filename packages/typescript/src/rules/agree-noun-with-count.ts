/**
 * @fileoverview agree-noun-with-count — report a count in front of a fixed plural ("1 rules"), and a plural built by
 * adding an "s" in a conditional.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { LOG_RECEIVER } from "../utils/built-in-names.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { COMPARISON_OPERATOR } from "../utils/syntax-kinds.js";

const NAME = "agree-noun-with-count";
const COUNT_NAME = /(?:^|_)(?:count|total)$|(?:Count|Total)$|^(?:count|num|numberOf|total)(?=[A-Z_])/u;
/** A text, or a mean such as "1.0 messages", which takes the plural. */
const OTHER_NAME = /(?:Label|Name|Text|_label|_name|_text)$|^(?:average|avg|mean|median)(?=[A-Z_])/u;
const SIZE_NAMES: ReadonlySet<string> = new Set(["length", "size"]);
/** `maxAgeDays` holds a setting, often for a database interval, and `props.children` holds elements. */
const NAMES_NO_COUNT = /^(?:children|days|hours|milliseconds|minutes|months|seconds|weeks|years)$/u;
const INTERVAL = /\binterval\s+'-?$/iu;
const FORMATTER = /^(?:String|format\p{L}*|toLocaleString|toString)$/u;
const CONNECTIVE = "a|across|after|an|and|are|as|at|before|between|but|by|for|from|if|in|into|is|of|on|or|over|per|than|that|the|to|was|were|when|which|with";
/** Verbs, adverbs and nouns that end in "s" without being a plural. */
const NOT_PLURAL = "\\p{Ll}*(?:ss|us|is)|always|appears|as|belongs|does|equals|exceeds|fails|fils|fps|gets|goes|has|its|makes|means|needs|news|plus|perhaps|remains|rps|seems|series|sms|sometimes|species|stays|takes|was|yes";
/** Up to two describing words, then the plural: " live scenarios". */
const FIXED_PLURAL = new RegExp(
  `^ (?:(?!(?:${CONNECTIVE}|${NOT_PLURAL}) )\\p{Ll}[\\p{Ll}-]* ){0,2}?(?!(?:${NOT_PLURAL})(?!\\p{L}))(\\p{Ll}{2,}s|children|people)(?![\\p{L}\\p{N}_:/=(-])`,
  "u",
);
const CONSTANT = /^\p{Lu}[\p{Lu}\p{N}_]+$/u;

type JsxChildren = ESTree.JSXElement["children"];

interface Comparison {
  readonly left: Node;
  readonly right: Node;
  readonly operator: string;
}

interface Candidate {
  readonly node: Node;
  readonly count: Node;
  readonly plural: string;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Let the noun after a count agree with it, so that one item does not read \"1 rules\".",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      fixedPlural: "When `{{count}}` is 1, this reads \"1 {{plural}}\". Choose the noun from the count with the project's plural helper.",
      builtPlural: "This builds a plural by adding \"{{suffix}}\". Choose between whole words with the project's plural helper.",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
    let comparisons: Comparison[] = [];
    const consider = (node: Node, value: Node, following: string): void => {
      const plural = FIXED_PLURAL.exec(following);
      const count = plural?.[1] === undefined ? null : countIn(value, plural[1]);
      if (plural !== null && count !== null) candidates.push({ node, count, plural: plural[0].trim() });
    };
    return {
      before() {
        candidates = [];
        comparisons = [];
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isStoryFile(file) && !isScriptFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      BinaryExpression(node: ESTree.BinaryExpression): void {
        const boundsLoop = node.parent.type === "ForStatement" && node.parent.test === node;
        if (COMPARISON_OPERATOR.test(node.operator) && !boundsLoop) comparisons.push(node);
      },
      SwitchStatement(node: ESTree.SwitchStatement): void {
        for (const { test } of node.cases) {
          if (test !== null) comparisons.push({ left: node.discriminant, right: test, operator: "===" });
        }
      },
      ConditionalExpression(node: ESTree.ConditionalExpression): void {
        const suffix = suffixOf(node);
        if (suffix !== null) context.report({ node, messageId: "builtPlural", data: { suffix } });
      },
      JSXElement(node: ESTree.JSXElement): void {
        eachCountedText(node.children, consider);
      },
      JSXFragment(node: ESTree.JSXFragment): void {
        eachCountedText(node.children, consider);
      },
      TemplateLiteral(node: ESTree.TemplateLiteral): void {
        if (node.parent.type === "TaggedTemplateExpression" || isDiagnostic(node)) return;
        for (const [index, expression] of node.expressions.entries()) {
          if (INTERVAL.test(node.quasis[index]?.value.cooked ?? "")) continue;
          consider(expression, expression, node.quasis[index + 1]?.value.cooked ?? "");
        }
      },
      "Program:exit"(): void {
        for (const { node, count, plural } of candidates) {
          if (comparisons.some((comparison) => excludesOne(comparison, count, context.sourceCode))) continue;
          context.report({ node, messageId: "fixedPlural", data: { count: context.sourceCode.getText(count), plural } });
        }
      },
    };
  },
});

/** The number an expression prints, when its name says that it counts something or repeats the printed plural. */
function countIn(value: Node, plural: string): Node | null {
  const node = unwrapExpression(value);
  switch (node.type) {
    case "CallExpression": {
      const formatted = formattedValue(node);
      return formatted === null ? null : countIn(formatted, plural);
    }
    case "LogicalExpression":
      return node.operator === "&&" ? null : countIn(node.left, plural);
    case "Identifier":
    case "MemberExpression":
      return namesCount(node, plural) ? node : null;
    default:
      return null;
  }
}

/** The value inside `String(value)`, `formatCount(value)` or `value.toLocaleString()`. */
function formattedValue(call: ESTree.CallExpression): Node | null {
  const callee = unwrapExpression(call.callee);
  const name = nameOf(callee) ?? "";
  if (!FORMATTER.test(name)) return null;
  if (callee.type === "MemberExpression" && !name.startsWith("format")) return callee.object;
  return call.arguments[0] ?? null;
}

function namesCount(node: Node, plural: string): boolean {
  const name = nameOf(node) ?? "";
  if (CONSTANT.test(rootName(node)) || OTHER_NAME.test(name)) return false;
  if (COUNT_NAME.test(name) || node.type === "MemberExpression" && SIZE_NAMES.has(name)) return true;
  const repeatsPlural = name.toLowerCase().endsWith(plural) || name.split("_").includes(plural);
  return repeatsPlural && !NAMES_NO_COUNT.test(plural);
}

function rootName(node: Node): string {
  const root = unwrapExpression(node);
  if (root.type === "MemberExpression") return rootName(root.object);
  return root.type === "Identifier" ? root.name : "";
}

function nameOf(node: Node): string | null {
  if (node.type === "Identifier") return node.name;
  return node.type === "MemberExpression" ? getPropertyName(node) : null;
}

/** Calls `visit` for each printed value and the text right behind it, across `{" "}` and an element around the value. */
function eachCountedText(
  children: JsxChildren,
  visit: (node: Node, value: Node, following: string) => void,
): void {
  for (const [index, child] of children.entries()) {
    const value = printedValue(child);
    if (value === null) continue;
    let [text, following] = ["", index + 1];
    const space = children[following];
    if (space !== undefined && isSpace(space)) [text, following] = [" ", following + 1];
    const next = children[following];
    if (next?.type !== "JSXText") continue;
    visit(child, value, collapse(text, next.value));
  }
}

function printedValue(child: JsxChildren[number]): Node | null {
  if (child.type === "JSXExpressionContainer") return child.expression.type === "JSXEmptyExpression" ? null : child.expression;
  const [only, ...rest] = child.type === "JSXElement" ? child.children : [];
  return only?.type === "JSXExpressionContainer" && rest.length === 0 ? printedValue(only) : null;
}

function isSpace(child: JsxChildren[number]): boolean {
  return child.type === "JSXExpressionContainer" && child.expression.type === "Literal" && child.expression.value === " ";
}

/** The text as JSX renders it: a line break and the indentation around it disappear at the start of a text. */
function collapse(before: string, text: string): string {
  return before + text.replace(/^\s*\n\s*/u, "").replaceAll(/\s+/gu, " ");
}

/** Text for the people who run the system, where "1 rows" is good enough. */
function isDiagnostic(node: Node): boolean {
  const { parent } = node;
  switch (parent?.type) {
    case "BinaryExpression":
    case "ConditionalExpression":
    case "LogicalExpression":
    case "ObjectExpression":
    case "Property":
      return isDiagnostic(parent);
    case "NewExpression":
      return /(?:Error|Exception)$/u.test(nameOf(unwrapExpression(parent.callee)) ?? "");
    case "CallExpression": {
      const callee = unwrapExpression(parent.callee);
      return callee.type === "MemberExpression" && LOG_RECEIVER.test(nameOf(unwrapExpression(callee.object)) ?? "");
    }
    default:
      return false;
  }
}

/** Whether the file compares the count with something that can tell one from many, so a branch may own the singular. */
function excludesOne({ left, right, operator }: Comparison, count: Node, source: SourceCode): boolean {
  const text = plainText(count, source);
  const other = plainText(left, source) === text ? right : plainText(right, source) === text ? left : null;
  if (other === null) return false;
  if (other.type === "Literal") return typeof other.value === "number" && other.value > 0;
  return /^[<>]/u.test(operator);
}

/** The source of a value without its default, optional chaining and non-null marks: `(a?.b ?? 0)` and `a!.b` are `a.b`. */
function plainText(value: Node, source: SourceCode): string {
  const node = unwrapExpression(value);
  if (node.type === "LogicalExpression" && node.operator !== "&&") return plainText(node.left, source);
  return source.getText(node).replaceAll("?.[", "[").replaceAll("?.", ".").replaceAll(/!(?=[.[)]|$)|\s/gu, "");
}

/** The letters a conditional adds to a noun for every number but one, or null for a verb and inside a plural helper. */
function suffixOf(node: ESTree.ConditionalExpression): string | null {
  const test = unwrapExpression(node.test);
  if (test.type !== "BinaryExpression" || !isOne(test.left) && !isOne(test.right) || followsVariable(node)) return null;
  const singularFirst = /^==/u.test(test.operator) || /^<=/u.test(test.operator) && isOne(test.right);
  const [singular, plural] = singularFirst ? [node.consequent, node.alternate] : [node.alternate, node.consequent];
  if (singular.type !== "Literal" || singular.value !== "" || plural.type !== "Literal") return null;
  return plural.value === "s" || plural.value === "es" ? plural.value : null;
}

/** `${noun}${count === 1 ? "" : "s"}` and `return count === 1 ? "" : "s"` are the helper that this rule asks for. */
function followsVariable(node: ESTree.ConditionalExpression): boolean {
  const { parent } = node;
  if (parent.type === "ReturnStatement" || parent.type === "ArrowFunctionExpression") return true;
  if (parent.type !== "TemplateLiteral") return false;
  const index = parent.expressions.indexOf(node);
  return index > 0 && parent.quasis[index]?.value.cooked === "";
}

function isOne(node: Node): boolean {
  return node.type === "Literal" && node.value === 1;
}
