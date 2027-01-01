/**
 * @fileoverview no-month-shift-overflow — a date moved by months must not run into the month after the intended one.
 *
 * `setMonth` and the `Date` constructor keep the day of the month. A day that the new month lacks is carried over into
 * the next month. The rule reports a month counted from `getMonth()` unless something shows that the day always exists.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName } from "../utils/intl.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { sameTokens } from "../utils/same-tokens.js";
import { behindConstants } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-month-shift-overflow";
/** How many operators are followed to a `getMonth()`. */
const MAX_DEPTH = 8;
const MONTHS_PER_YEAR = 12;
/** Every month has this day. */
const LAST_COMMON_DAY = 28;

const MONTH_READ = /\.get(?:UTC)?Month\b/u;
const SET_MONTH = /^set(?:UTC)?Month$/u;
const GET_MONTH = /^get(?:UTC)?Month$/u;
const GET_DAY = /^get(?:UTC)?Date$/u;
/** The setters that can choose a day, with the position of that argument. */
const DAY_ARGUMENT: ReadonlyMap<string, number> = new Map([
  ["setDate", 0], ["setUTCDate", 0], ["setMonth", 1], ["setUTCMonth", 1], ["setFullYear", 2], ["setUTCFullYear", 2],
]);
/** A date named after a month is taken as the first of it, but `lastMonth` and `endOfMonth` may hold a late day. */
const MONTH_NAME = /^(?!end|last|sub|add|prev|next)\w*month$/iu;
const MONTH_START_NAME = /^(?:get)?(?:start|first|begin)\w*(?:month|quarter|year)$|(?:month|quarter|year)_?(?:start|begin)$/iu;
/** Text that ends in a day every month has, such as `${month}-01` with or without a time. */
const COMMON_DAY_TEXT = /[-/](?:0[1-9]|1\d|2[0-8])(?:T[^`"']*)?[`"']/u;
const DATE: ReadonlySet<string> = new Set(["Date"]);

/** A month counted from `date.getMonth()`; `months` is `NaN` when the distance is unknown. */
type Shift = Readonly<{ date: Node; months: number }>;
/** A call such as `date.setDate(1)`. */
type DayChoice = Readonly<{ call: Node; date: Node; isFixed: boolean }>;
type Search = Readonly<{ source: SourceCode; choices: readonly DayChoice[]; shift: Node; seen: Set<TsVariable> }>;
type Candidate = Readonly<{ node: Node; date: Node; isUtc: boolean }>;

function methodCall(node: Node) {
  const call = unwrapChain(node);
  const callee = call.type === "CallExpression" ? unwrapExpression(call.callee) : null;
  if (call.type !== "CallExpression" || callee?.type !== "MemberExpression") return null;
  return { receiver: unwrapExpression(callee.object), name: getPropertyName(callee) ?? "", args: call.arguments };
}

// The shift of a month argument. Whole years keep the month, so only a leap day can move.
function movedMonth(node: Node, source: SourceCode): Shift | null {
  const shift = monthShift(node, source);
  return shift === null || shift.months % MONTHS_PER_YEAR === 0 ? null : shift;
}

function monthShift(node: Node, source: SourceCode, depth = 0): Shift | null {
  const value = behindConstants(node, source);
  const call = methodCall(value);
  if (call !== null && GET_MONTH.test(call.name)) return { date: call.receiver, months: 0 };
  if (value.type !== "BinaryExpression" || (value.operator !== "+" && value.operator !== "-") || depth > MAX_DEPTH) return null;
  const left = monthShift(value.left, source, depth + 1);
  if (left !== null) {
    const moved = monthCount(value.right, source);
    return { date: left.date, months: value.operator === "+" ? left.months + moved : left.months - moved };
  }
  const right = value.operator === "+" ? monthShift(value.right, source, depth + 1) : null;
  return right === null ? null : { date: right.date, months: right.months + monthCount(value.left, source) };
}

// A number of months. Any product with whole years, such as `years * 12`, counts as none.
function monthCount(node: Node, source: SourceCode, depth = 0): number {
  const value = behindConstants(node, source);
  if (value.type === "BinaryExpression" && value.operator === "*" && depth <= MAX_DEPTH) {
    const factors = [monthCount(value.left, source, depth + 1), monthCount(value.right, source, depth + 1)];
    return factors.some((factor) => factor % MONTHS_PER_YEAR === 0) ? 0 : factors.reduce((product, factor) => product * factor, 1);
  }
  const count = staticValue(value)?.value;
  return typeof count === "number" ? count : Number.NaN;
}

// The date whose day is kept in `date.getDate()` or `date.getDate() - 1`.
function keptDay(node: Node, source: SourceCode): Node | null {
  const value = behindConstants(node, source);
  const call = methodCall(value.type === "BinaryExpression" ? behindConstants(value.left, source) : value);
  return call !== null && GET_DAY.test(call.name) ? call.receiver : null;
}

// `date.setDate(1)` or a clamp, but not `date.setDate(date.getDate() - 1)`, which only moves the date.
function dayChoice(node: Node, source: SourceCode): DayChoice | null {
  const call = methodCall(node);
  const day = call?.args[DAY_ARGUMENT.get(call.name) ?? call.args.length];
  if (call === null || day === undefined || keptDay(day, source) !== null) return null;
  return { call: node, date: call.receiver, isFixed: staticValue(behindConstants(day, source)) !== null };
}

// Whether a fixed day is set straight after the shift, when the date may already be in the wrong month.
function comesTooLate({ call, isFixed }: DayChoice, shift: Node): boolean {
  const statement = parentOf(outerExpression(call));
  const block = statement?.type === "ExpressionStatement" ? parentOf(statement) : null;
  return isFixed && call.range[0] > shift.range[0] && (block?.type === "BlockStatement" || block?.type === "Program") &&
    block.range[0] <= shift.range[0] && shift.range[1] <= block.range[1];
}

function isSameDate(left: Node, right: Node, source: SourceCode): boolean {
  if (left.type !== "Identifier" || right.type !== "Identifier") return left.type === right.type && sameTokens(left, right, source);
  return left.name === right.name && findVariable(source.getScope(left), left.name) === findVariable(source.getScope(right), right.name);
}

function hasChosenDay(date: Node, { source, choices, shift }: Search): boolean {
  return choices.some((choice) => isSameDate(choice.date, date, source) && !comesTooLate(choice, shift));
}

// Whether the code shows that the date holds a day every month has, or repairs it.
function hasCommonDay(node: Node, search: Search): boolean {
  const { source } = search;
  const value = unwrapChain(node);
  const follow = (next: Node | undefined): boolean => next !== undefined && hasCommonDay(next, search);
  if (hasChosenDay(value, search)) return true;
  switch (value.type) {
    case "Identifier":
      return bindingHasCommonDay(value, search);
    case "MemberExpression":
      return namesMonthStart(getPropertyName(value) ?? "");
    case "ArrowFunctionExpression":
      return follow(value.body);
    case "LogicalExpression":
      return follow(value.left) || follow(value.right);
    case "NewExpression":
      return isGlobalName(source, value.callee, DATE) && (value.arguments.length > 1 ? isCommonDay(value.arguments[2], source) : follow(value.arguments[0]));
    case "CallExpression": {
      const call = methodCall(value);
      if (call?.name === "UTC" && isGlobalName(source, call.receiver, DATE)) return isCommonDay(call.args[2], source);
      const day = call?.args[DAY_ARGUMENT.get(call.name) ?? call.args.length];
      if (day !== undefined) return isCommonDay(day, source);
      const callee = unwrapExpression(value.callee);
      return MONTH_START_NAME.test(call?.name ?? (callee.type === "Identifier" ? callee.name : "")) || follow(call?.receiver) || value.arguments.some(follow);
    }
    default:
      return COMMON_DAY_TEXT.test(source.getText(value));
  }
}

function namesMonthStart(name: string): boolean {
  return MONTH_NAME.test(name) || MONTH_START_NAME.test(name);
}

// The same question for a name: what it is called, what it starts with and what is assigned to it.
function bindingHasCommonDay(identifier: Identifier, search: Search): boolean {
  const { source, seen } = search;
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null) return namesMonthStart(identifier.name);
  if (seen.has(variable)) return false;
  seen.add(variable);
  const declaration = variable.defs[0]?.node;
  const initial = declaration?.type === "VariableDeclarator" ? declaration.init : stateOfUpdater(variable, source);
  // `const month = new Date()` still holds today's day.
  const isNamed = initial?.type !== "NewExpression" && namesMonthStart(identifier.name);
  if (isNamed || (initial !== null && hasCommonDay(initial, search))) return true;
  return variable.references.some((reference) => {
    const assignment = parentOf(reference.identifier);
    return assignment?.type === "AssignmentExpression" && assignment.left === reference.identifier && hasCommonDay(assignment.right, search);
  });
}

// `useState(...)` for the parameter of `setView((view) => ...)`.
function stateOfUpdater(variable: TsVariable, source: SourceCode): Node | null {
  const updater = variable.defs[0]?.name.parent;
  const call = updater?.type === "ArrowFunctionExpression" ? parentOf(updater) : null;
  if (call?.type !== "CallExpression" || call.callee.type !== "Identifier") return null;
  const setter = findVariable(source.getScope(call), call.callee.name)?.defs[0]?.node;
  return setter?.type === "VariableDeclarator" && setter.id.type === "ArrayPattern" ? setter.init : null;
}

// Without a day, `new Date(year, month)` is the first of the month.
function isCommonDay(day: Node | undefined, source: SourceCode): boolean {
  if (day === undefined) return true;
  const value = staticValue(behindConstants(day, source))?.value;
  return typeof value === "number" && value >= 1 && value <= LAST_COMMON_DAY;
}

// `next` in `const next = new Date(Date.UTC(...))`.
function resultOf(node: Node): Node | null {
  const value = outerExpression(node);
  const owner = parentOf(value);
  if (owner?.type === "NewExpression" && owner.arguments[0] === value) return resultOf(owner);
  return owner?.type === "VariableDeclarator" && owner.init === value ? owner.id : null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Keep a date that is moved by months inside the intended month.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      overflow:
        "This keeps the day of the month, and a day that the new month lacks runs into the next one: one month before 31 March 2026 becomes 3 March. Go back to the last day of the intended month with `if (date.{{getDay}}() !== day) date.{{setDay}}(0)`, or pass day 1 if only the month matters.",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    let candidates: Candidate[] = [];
    let choices: DayChoice[] = [];

    // `new Date(year, month - 1, date.getDate())`, also inside `Date.UTC`.
    function checkParts(node: ESTree.CallExpression | ESTree.NewExpression, isUtc: boolean): void {
      const [, month, day] = node.arguments;
      const date = day === undefined ? null : keptDay(day, source);
      if (month !== undefined && date !== null && movedMonth(month, source) !== null) candidates.push({ node, date, isUtc });
    }

    function checkSetter(node: ESTree.CallExpression, { receiver, name, args: [month, day] }: NonNullable<ReturnType<typeof methodCall>>): void {
      if (!SET_MONTH.test(name) || month === undefined || (day !== undefined && keptDay(day, source) === null)) return;
      const shift = movedMonth(month, source);
      // A store or a component can have a `setMonth` of its own.
      const isDate = shift !== null && (isSameDate(shift.date, receiver, source) || behindConstants(receiver, source).type === "NewExpression");
      if (isDate) candidates.push({ node, date: receiver, isUtc: name === "setUTCMonth" });
    }

    return {
      before() {
        source = context.sourceCode;
        candidates = [];
        choices = [];
        const file = { filename: context.filename, cwd: context.cwd };
        return MONTH_READ.test(source.text) && !isTestFile(file) && !isStoryFile(file) && !isGeneratedFile(file, source.text);
      },
      NewExpression(node) {
        if (isGlobalName(source, node.callee, DATE)) checkParts(node, false);
      },
      CallExpression(node) {
        const call = methodCall(node);
        if (call === null) return;
        if (call.name === "UTC" && isGlobalName(source, call.receiver, DATE)) checkParts(node, true);
        checkSetter(node, call);
        const choice = dayChoice(node, source);
        if (choice !== null) choices.push(choice);
      },
      "Program:exit"() {
        for (const { node, date, isUtc } of candidates) {
          const search = { source, choices, shift: node, seen: new Set<TsVariable>() };
          const result = resultOf(node);
          if (hasCommonDay(date, search) || (result !== null && hasChosenDay(result, search))) continue;
          context.report({ node, messageId: "overflow", data: isUtc ? { getDay: "getUTCDate", setDay: "setUTCDate" } : { getDay: "getDate", setDay: "setDate" } });
        }
      },
    };
  },
});
