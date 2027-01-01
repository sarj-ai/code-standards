/** @fileoverview no-rounding-after-unit-choice — a number rounded after its unit was chosen shows a full unit of the smaller kind. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { statementsOf } from "../utils/loop-flow.js";
import { isGeneratedFile } from "../utils/paths.js";
import { textWithoutSpaces } from "../utils/same-tokens.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-rounding-after-unit-choice";
/** How many of a unit make the next one: hours, seconds and minutes, thousands, bytes. */
const FULL_UNITS: ReadonlySet<number> = new Set([24, 60, 1000, 1024]);

/** The code for values below a limit, and the code for the others. */
interface Branches { readonly small: readonly Node[]; readonly big: readonly Node[] }
interface Condition extends Branches { readonly test: Node; readonly operator: "<" | ">=" }
interface Choice extends Branches { readonly limit: number }

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not round a number after its unit was chosen or split off.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      split: "The rest is rounded after the bigger unit was split off, so {{value}} gives 1 and {{shown}}. Round the total to the smallest unit shown, then split the rounded total.{{hint}}",
      threshold: "The unit is chosen before the number is rounded, so {{value}}, which is less than {{limit}}, shows as `{{shown}}`. Choose the unit by the rounded number. If the bigger unit is rounded too, give it the original number; if it is cut with `Math.floor` or `%`, give it the rounded one.{{hint}}",
    },
  },
  createOnce(context) {
    return {
      before: () => !isGeneratedFile(context, context.sourceCode.text),
      CallExpression(node) {
        const source = context.sourceCode;
        const { argument, digits } = roundingOf(node);
        if (argument === undefined) return;
        const { value, divisor } = quotientOf(argument, source);
        // Digits that vary, as in `toFixed(n < 10 ? 1 : 0)`, count as two at most and are not shown.
        const step = divisor / 10 ** (digits ?? 2);
        const isRest = value.type === "BinaryExpression" && value.operator === "%";
        const around = parentOf(outerExpression(node));
        const unit = around?.type === "BinaryExpression" && around.operator === "/" ? divisor * (numberOf(around.right, source) ?? 1) : divisor;
        const total = isRest ? value.left : value;
        const choice = isRest ? null : lowestChoice(node, value, source);
        const limit = isRest ? numberOf(value.right, source) : choice?.limit;
        if (limit == null || !FULL_UNITS.has(limit / unit) || wasRoundedTo(total, step, source) || isCorrected(node, limit / unit, source)) return;
        const example = (most: number): string => String(Number((most - (step < 4 ? step / 4 : Math.floor(step / 4))).toFixed(6)));
        const hint = step <= 1 ? " If only whole numbers arrive here, this rounding is not needed." : "";
        const shown = (limit / unit).toFixed(digits ?? 0);
        if (choice === null) {
          if (isSplitOff(total, limit, node, source)) context.report({ node, messageId: "split", data: { value: example(2 * limit), shown, hint } });
        } else if (namesNextUnit(choice, limit / unit, node, value, source)) {
          context.report({ node, messageId: "threshold", data: { value: example(limit), limit: String(limit), shown: shown + unitAfter(node, source), hint } });
        }
      },
    };
  },
});

function mathMethod(node: Node): string | null {
  return node.type === "CallExpression" && node.callee.type === "MemberExpression" && node.callee.object.type === "Identifier" &&
    node.callee.object.name === "Math" ? getPropertyName(node.callee) : null;
}

function roundingOf(call: ESTree.CallExpression): { readonly argument?: Node | undefined; readonly digits: number | null } {
  if (["ceil", "round"].includes(mathMethod(call) ?? "")) return { argument: call.arguments[0], digits: 0 };
  if (call.callee.type !== "MemberExpression" || getPropertyName(call.callee) !== "toFixed") return { digits: null };
  const digits = call.arguments.length > 0 ? staticValue(call.arguments[0])?.value : 0;
  return { argument: call.callee.object, digits: typeof digits === "number" && digits >= 0 && digits <= 100 ? digits : null };
}

function numberOf(node: Node, source: SourceCode): number | null {
  const fixed = staticValue(node)?.value;
  if (typeof fixed === "number") return fixed;
  if (node.type === "BinaryExpression" && node.operator === "*") {
    const [left, right] = [numberOf(node.left, source), numberOf(node.right, source)];
    return left === null || right === null ? null : left * right;
  }
  return earlierConstValue(node, source) === node ? null : numberOf(earlierConstValue(node, source), source);
}

function earlierConstValue(node: Node, source: SourceCode): Node {
  return node.type === "Identifier" ? stableConstInitializer(source, node)?.value ?? node : node;
}

function someNode(node: Node, source: SourceCode, test: (node: Node) => boolean): boolean {
  return test(node) || forEachAstChild(node, source.visitorKeys, (child) => someNode(child, source, test));
}

function quotientOf(node: Node, source: SourceCode): { readonly value: Node; readonly divisor: number } {
  // A name for a divided value stands for the division itself.
  const value = unwrapExpression(node);
  const math = earlierConstValue(value, source);
  const factor = math.type === "BinaryExpression" && ["*", "/"].includes(math.operator) ? numberOf(math.right, source) : null;
  if (factor === null || math.type !== "BinaryExpression") return { value, divisor: 1 };
  const inner = quotientOf(math.left, source);
  return { value: inner.value, divisor: math.operator === "/" ? inner.divisor * factor : inner.divisor / factor };
}

function isSame(left: Node, right: Node, source: SourceCode): boolean {
  return textWithoutSpaces(left, source) === textWithoutSpaces(right, source);
}

function wasRoundedTo(node: Node, step: number, source: SourceCode, seen: readonly string[] = []): boolean {
  let value = unwrapExpression(node);
  if (value.type === "UnaryExpression") value = value.argument;
  if (value.type === "CallExpression" && value.callee.type === "Identifier" && value.callee.name === "Number") value = value.arguments[0] ?? value;
  const digits = ["floor", "trunc"].includes(mathMethod(value) ?? "") ? 0 : value.type === "CallExpression" ? roundingOf(value).digits : null;
  if (digits !== null) return 1 / 10 ** digits >= step;
  if (value.type !== "Identifier" || seen.includes(value.name)) return false;
  return findVariable(source.getScope(value), value.name)?.references
    .some(({ writeExpr }) => writeExpr != null && wasRoundedTo(writeExpr, step, source, [...seen, value.name])) === true;
}

function isCorrected(node: Node, full: number, source: SourceCode): boolean {
  const declarator = parentOf(outerExpression(node));
  if (declarator?.type === "CallExpression" && mathMethod(declarator) === "min") return declarator.arguments.some((most) => (numberOf(most, source) ?? full) < full);
  return declarator?.type === "VariableDeclarator" && source.getDeclaredVariables(declarator).some(({ references }) => references.some(({ identifier }) => {
    const test = parentOf(identifier);
    return test?.type === "BinaryExpression" && /[<=>]/u.test(test.operator) && [test.left, test.right].some((side) => [full - 1, full].includes(numberOf(side, source) ?? 0));
  }));
}

function isSplitOff(total: Node, size: number, rest: Node, source: SourceCode): boolean {
  const whole = quotientOf(total, source);
  return someNode(enclosingFunction(rest) ?? source.ast, source, (node) => {
    const argument = ["floor", "trunc"].includes(mathMethod(node) ?? "") && node.type === "CallExpression" ? node.arguments[0] :
      node.type === "BinaryExpression" && node.operator === "|" ? node.left : undefined;
    const { value, divisor } = argument ? quotientOf(argument, source) : { value: node, divisor: 0 };
    const split = quotientOf(value.type === "BinaryExpression" && value.operator === "%" ? value.left : value, source);
    return divisor * split.divisor === size * whole.divisor && isSame(split.value, whole.value, source);
  });
}

function lowestChoice(node: Node, value: Node, source: SourceCode): Choice | null {
  let lowest: Choice | null = null;
  for (const { test, operator, small, big } of conditionsAround(node)) {
    if (test.type !== "BinaryExpression" || test.operator !== operator || !limitsValue(test.left, value, source)) continue;
    const limit = (numberOf(test.right, source) ?? Infinity) * quotientOf(test.left, source).divisor;
    if (lowest === null || limit < lowest.limit) lowest = { limit, small, big };
  }
  return lowest;
}

function limitsValue(tested: Node, value: Node, source: SourceCode): boolean {
  // A limit on the absolute value also limits the value itself.
  const size = quotientOf(tested, source).value;
  const absolute = earlierConstValue(size, source);
  return isSame(size, value, source) ||
    absolute.type === "CallExpression" && mathMethod(absolute) === "abs" && absolute.arguments.some((argument) => isSame(argument, value, source));
}

function* conditionsAround(node: Node): Generator<Condition> {
  for (let child = node, parent = parentOf(node); parent !== null; child = parent, parent = parentOf(parent)) {
    if (parent.type === "ConditionalExpression" || parent.type === "IfStatement") yield* conditionOnBranch(parent, child);
    yield* guardsBefore(child, statementsOf(parent));
  }
}

function* conditionOnBranch(choice: ESTree.ConditionalExpression | ESTree.IfStatement, branch: Node): Generator<Condition> {
  const { test, consequent, alternate } = choice;
  if (branch === consequent) yield { test, operator: "<", small: [branch], big: alternate ? [alternate] : codeAfterExit(choice, consequent) };
  if (branch === alternate) yield { test, operator: ">=", small: [branch], big: [consequent] };
}

function* guardsBefore(node: Node, statements: readonly Node[]): Generator<Condition> {
  for (const guard of statements) {
    if (guard.type !== "IfStatement" || guard.range[1] > node.range[0]) continue;
    const small = codeAfterExit(guard, guard.consequent);
    if (small.length > 0) yield { test: guard.test, operator: ">=", small, big: [guard.consequent] };
  }
}

function codeAfterExit(statement: Node, branch: Node): readonly Node[] {
  if (!unconditionallyTerminates(branch)) return [];
  const statements = statementsOf(parentOf(statement) ?? statement);
  return statements.slice(statements.indexOf(statement) + 1);
}

function namesNextUnit({ small, big }: Choice, full: number, rounding: Node, value: Node, source: SourceCode): boolean {
  const smallWords = wordsIn(small, source);
  // Words that both branches show, such as a currency, are not a unit.
  const isCurrency = full >= 1000 && smallWords.isSubsetOf(wordsIn(big, source));
  const hasBig = (test: (node: Node) => boolean): boolean => big.some((side) => someNode(side, source, test));
  return smallWords.size > 0 && !isCurrency && !hasBig((node) => isSame(node, rounding, source)) &&
    hasBig((node) => isSame(quotientOf(node, source).value, value, source));
}

function wordsIn(nodes: readonly Node[], source: SourceCode): ReadonlySet<string> {
  const found: string[] = [];
  nodes.forEach((root) => someNode(root, source, (node) => {
    if (node.type === "TemplateElement") found.push(node.value.raw);
    else if (node.type === "JSXText" || node.type === "Literal" && typeof node.value === "string") found.push(String(node.value));
    else if (node.type === "MemberExpression" && parentOf(node)?.type !== "CallExpression") found.push(getPropertyName(node) ?? "");
    return false;
  }));
  return new Set(found.join(" ").match(/\p{L}+/gu));
}

function unitAfter(node: Node, source: SourceCode): string {
  return /^[^`$;{}\n]*\}(?<unit>\s?\p{L}+)/u.exec(source.text.slice(node.range[1]))?.groups?.["unit"] ?? "";
}
