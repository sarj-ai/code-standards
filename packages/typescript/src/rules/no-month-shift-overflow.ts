/**
 * @fileoverview no-month-shift-overflow — a date moved by months or years must not overflow into the next month.
 *
 * `setMonth`, `setFullYear` and the `Date` constructor keep the day of the month. A day that the target month lacks
 * carries over into the next month, including a leap day across a year shift. The rule reports a month counted from
 * `getMonth()` or a year counted from `getFullYear()` unless something shows that the day always exists or is repaired.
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
/** How many operators are followed to a `getMonth()` or `getFullYear()`. */
const MAX_DEPTH = 8;
const MONTHS_PER_YEAR = 12;
const FEBRUARY = 1;
/** Every month has this day. */
const LAST_COMMON_DAY = 28;
const MAX_MONTH_DAY = 31;

const DATE_READ = /\.get(?:UTC)?(?:Month|FullYear)\b/u;
const SET_MONTH = /^set(?:UTC)?Month$/u;
const SET_FULL_YEAR = /^set(?:UTC)?FullYear$/u;
const GET_MONTH = /^get(?:UTC)?Month$/u;
const GET_FULL_YEAR = /^get(?:UTC)?FullYear$/u;
const GET_DAY = /^get(?:UTC)?Date$/u;
/** The setters that can choose a day, with the position of that argument. */
const DAY_ARGUMENT: ReadonlyMap<string, number> = new Map([
  ["setDate", 0], ["setUTCDate", 0], ["setMonth", 1], ["setUTCMonth", 1], ["setFullYear", 2], ["setUTCFullYear", 2],
]);
/** The setters that can choose a month, with the position of that argument. */
const MONTH_ARGUMENT: ReadonlyMap<string, number> = new Map([
  ["setMonth", 0], ["setUTCMonth", 0], ["setFullYear", 1], ["setUTCFullYear", 1],
]);
/** A date named after a month is taken as the first of it, but `lastMonth` and `endOfMonth` may hold a late day. */
const MONTH_NAME = /^(?!end|last|sub|add|prev|next)\w*month$/iu;
const MONTH_START_NAME = /^(?:get)?(?:start|first|begin)\w*(?:month|quarter|year)$|(?:month|quarter|year)_?(?:start|begin)$/iu;
/** Text that ends in a day every month has, such as `${month}-01` with or without a time. */
const COMMON_DAY_TEXT = /[-/](?:0[1-9]|1\d|2[0-8])(?:T[^`"']*)?[`"']/u;
/** ISO-like date text whose month is statically not February. */
const NON_FEB_DATE_TEXT = /[`"']\d{4}[-/](?:0[13-9]|1[0-2])[-/](?:0[1-9]|[12]\d|3[01])(?:T[^`"']*)?[`"']/u;
const DATE: ReadonlySet<string> = new Set(["Date"]);
const MATH: ReadonlySet<string> = new Set(["Math"]);

type ShiftKind = "month" | "year";
type ChoiceDirection = "before" | "after" | "both";
/** A month or year offset from `date.getMonth()` / `date.getFullYear()`; `delta` is `NaN` when unknown. */
type Offset = Readonly<{ date: Node; delta: number; hasWholeYears: boolean }>;
type Shift = Readonly<{ date: Node; kind: ShiftKind }>;
type KeptDay = Readonly<{ date: Node; subtracted: boolean }>;
/** A call such as `date.setDate(1)` or `date.setDate(0)`. */
type DayChoice = Readonly<{ call: Node; date: Node; isCommon: boolean; isFixed: boolean }>;
/** A call such as `date.setMonth(5)` that places the date outside February. */
type NonFebChoice = Readonly<{ call: Node; date: Node }>;
type Search = Readonly<{
  source: SourceCode;
  choices: readonly DayChoice[];
  nonFebChoices: readonly NonFebChoice[];
  shift: Node;
  seen: Set<TsVariable>;
}>;
type Candidate = Readonly<{
  node: Node;
  dayDate: Node;
  targetDate: Node | null;
  monthDate: Node | null;
  isUtc: boolean;
  kind: ShiftKind;
}>;

function methodCall(node: Node) {
  const call = unwrapChain(node);
  const callee = call.type === "CallExpression" ? unwrapExpression(call.callee) : null;
  if (call.type !== "CallExpression" || callee?.type !== "MemberExpression") return null;
  return { receiver: unwrapExpression(callee.object), name: getPropertyName(callee) ?? "", args: call.arguments };
}

// The shift of a month argument: either a month move, a non-zero whole-year move, or none.
function movedMonth(node: Node, source: SourceCode): Shift | null {
  const offset = getterOffset(node, GET_MONTH, true, source);
  if (offset === null) return null;
  if (offset.delta === 0) return offset.hasWholeYears ? { date: offset.date, kind: "year" } : null;
  if (Number.isFinite(offset.delta) && offset.delta % MONTHS_PER_YEAR === 0) return { date: offset.date, kind: "year" };
  return { date: offset.date, kind: "month" };
}

// A non-zero year shift from `date.getFullYear()` or `date.getUTCFullYear()`.
function movedYear(node: Node, source: SourceCode): Shift | null {
  const offset = getterOffset(node, GET_FULL_YEAR, false, source);
  if (offset === null || offset.delta === 0) return null;
  return { date: offset.date, kind: "year" };
}

function getterOffset(node: Node, getter: RegExp, trackWholeYears: boolean, source: SourceCode, depth = 0): Offset | null {
  const value = behindConstants(node, source);
  const call = methodCall(value);
  if (call !== null && getter.test(call.name)) return { date: call.receiver, delta: 0, hasWholeYears: false };
  if (value.type !== "BinaryExpression" || (value.operator !== "+" && value.operator !== "-") || depth > MAX_DEPTH) return null;
  const left = getterOffset(value.left, getter, trackWholeYears, source, depth + 1);
  if (left !== null) {
    const step = offsetCount(value.right, trackWholeYears, source);
    return {
      date: left.date,
      delta: value.operator === "+" ? left.delta + step.count : left.delta - step.count,
      hasWholeYears: left.hasWholeYears || step.isWholeYears,
    };
  }
  const right = value.operator === "+" ? getterOffset(value.right, getter, trackWholeYears, source, depth + 1) : null;
  if (right === null) return null;
  const step = offsetCount(value.left, trackWholeYears, source);
  return { date: right.date, delta: right.delta + step.count, hasWholeYears: right.hasWholeYears || step.isWholeYears };
}

// A numeric step. Resolves unary signs and products, keeping exact finite products and tracking dynamic year multiples.
function offsetCount(node: Node, trackWholeYears: boolean, source: SourceCode, depth = 0): { readonly count: number; readonly isWholeYears: boolean } {
  const value = behindConstants(node, source);
  if (depth > MAX_DEPTH) return { count: Number.NaN, isWholeYears: false };
  if (value.type === "UnaryExpression" && (value.operator === "-" || value.operator === "+")) {
    const inner = offsetCount(value.argument, trackWholeYears, source, depth + 1);
    return { count: value.operator === "-" ? -inner.count : inner.count, isWholeYears: inner.isWholeYears };
  }
  if (value.type === "BinaryExpression" && value.operator === "*") {
    return multiplyCount(value.left, value.right, trackWholeYears, source, depth + 1);
  }
  const count = staticValue(value)?.value;
  return { count: typeof count === "number" ? count : Number.NaN, isWholeYears: false };
}

function multiplyCount(
  leftNode: Node,
  rightNode: Node,
  trackWholeYears: boolean,
  source: SourceCode,
  depth: number,
): { readonly count: number; readonly isWholeYears: boolean } {
  const left = offsetCount(leftNode, trackWholeYears, source, depth);
  const right = offsetCount(rightNode, trackWholeYears, source, depth);
  if ((left.count === 0 && !left.isWholeYears) || (right.count === 0 && !right.isWholeYears)) {
    return { count: 0, isWholeYears: false };
  }
  if (!left.isWholeYears && !right.isWholeYears && Number.isFinite(left.count) && Number.isFinite(right.count)) {
    return { count: left.count * right.count, isWholeYears: false };
  }
  if (!trackWholeYears) return { count: Number.NaN, isWholeYears: false };
  const leftWhole = left.isWholeYears || (Number.isFinite(left.count) && left.count % MONTHS_PER_YEAR === 0);
  const rightWhole = right.isWholeYears || (Number.isFinite(right.count) && right.count % MONTHS_PER_YEAR === 0);
  const leftIntOrDynamic = !Number.isFinite(left.count) || Number.isInteger(left.count);
  const rightIntOrDynamic = !Number.isFinite(right.count) || Number.isInteger(right.count);
  if ((leftWhole && rightIntOrDynamic) || (rightWhole && leftIntOrDynamic)) {
    return { count: 0, isWholeYears: true };
  }
  return { count: Number.NaN, isWholeYears: false };
}

// Whether a month expression is statically known not to be February (where leap days never occur).
function isNonFebruaryMonth(node: Node | undefined, source: SourceCode): boolean {
  if (node === undefined) return false;
  const value = staticValue(behindConstants(node, source))?.value;
  return typeof value === "number" && Number.isInteger(value) && ((value % MONTHS_PER_YEAR) + MONTHS_PER_YEAR) % MONTHS_PER_YEAR !== FEBRUARY;
}

// Whether a day argument cannot roll a non-February month back into February (omitted or in 1..31, never 0).
function isInMonthDay(day: Node | undefined, source: SourceCode): boolean {
  if (day === undefined) return true;
  const value = staticValue(behindConstants(day, source))?.value;
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= MAX_MONTH_DAY;
}

// The date whose day is kept in `date.getDate()` or `date.getDate() - 1`.
function keptDay(node: Node, source: SourceCode): KeptDay | null {
  const value = behindConstants(node, source);
  if (value.type === "BinaryExpression") {
    const call = methodCall(behindConstants(value.left, source));
    if (call === null || !GET_DAY.test(call.name)) return null;
    const right = staticValue(behindConstants(value.right, source))?.value;
    const subtracted = value.operator === "-" && typeof right === "number" && right >= 1;
    return { date: call.receiver, subtracted };
  }
  const call = methodCall(value);
  return call !== null && GET_DAY.test(call.name) ? { date: call.receiver, subtracted: false } : null;
}

// `date.setDate(1)` or a clamp, but not `date.setDate(date.getDate() - 1)`, which only moves the date.
function dayChoice(node: Node, source: SourceCode): DayChoice | null {
  const call = methodCall(node);
  const day = call?.args[DAY_ARGUMENT.get(call.name) ?? call.args.length];
  if (call === null || day === undefined || keptDay(day, source) !== null) return null;
  return {
    call: node,
    date: call.receiver,
    isCommon: isCommonDay(day, source),
    isFixed: staticValue(behindConstants(day, source)) !== null,
  };
}

// `date.setMonth(5)` or `date.setMonth(0, 31)` puts the date outside February without rolling back via day 0.
function nonFebChoice(node: Node, source: SourceCode): NonFebChoice | null {
  const call = methodCall(node);
  const monthIndex = call === null ? undefined : MONTH_ARGUMENT.get(call.name);
  if (call === null || monthIndex === undefined) return null;
  const month = call.args[monthIndex];
  const day = call.args[monthIndex + 1];
  return isNonFebruaryMonth(month, source) && isInMonthDay(day, source) ? { call: node, date: call.receiver } : null;
}

// Whether a fixed day is set straight after the shift, when the date may already be in the wrong month.
function comesTooLate({ call, isFixed }: DayChoice, shift: Node): boolean {
  const statement = parentOf(outerExpression(call));
  const block = statement?.type === "ExpressionStatement" ? parentOf(statement) : null;
  return isFixed && call.range[0] > shift.range[0] && (block?.type === "BlockStatement" || block?.type === "Program") &&
    block.range[0] <= shift.range[0] && shift.range[1] <= block.range[1];
}

function enclosingFunction(node: Node): Node | null {
  let current: Node | null = parentOf(node);
  while (current !== null) {
    if (
      current.type === "FunctionDeclaration" ||
      current.type === "FunctionExpression" ||
      current.type === "ArrowFunctionExpression" ||
      current.type === "Program"
    ) {
      return current;
    }
    current = parentOf(current);
  }
  return null;
}

// Whether `a` and `b` live in mutually exclusive branches of the same `if`, ternary, or `switch`.
function inOppositeBranches(a: Node, b: Node): boolean {
  const ancestors = new Set<Node>();
  for (let current: Node | null = a; current !== null; current = parentOf(current)) ancestors.add(current);
  let child: Node = b;
  for (let parent = parentOf(b); parent !== null; child = parent, parent = parentOf(parent)) {
    if (ancestors.has(parent)) return separatesBranches(parent, child, ancestors);
  }
  return false;
}

function separatesBranches(parent: Node, child: Node, ancestors: ReadonlySet<Node>): boolean {
  if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") {
    if (parent.alternate === null) return false;
    if (child === parent.consequent) return ancestors.has(parent.alternate);
    return child === parent.alternate && ancestors.has(parent.consequent);
  }
  if (parent.type === "SwitchStatement" && child.type === "SwitchCase") {
    return parent.cases.some((branch) => branch !== child && ancestors.has(branch));
  }
  return false;
}

function isSameDate(left: Node, right: Node, source: SourceCode): boolean {
  if (left.type !== "Identifier" || right.type !== "Identifier") return left.type === right.type && sameTokens(left, right, source);
  return left.name === right.name && findVariable(source.getScope(left), left.name) === findVariable(source.getScope(right), right.name);
}

// Before the shift only a common day (1..28 or clamp) guarantees safety; after the shift only a repair on the target counts.
function hasChosenDay(date: Node, { source, choices, shift }: Search, direction: ChoiceDirection): boolean {
  const shiftFn = enclosingFunction(shift);
  return choices.some((choice) => {
    if (
      !isSameDate(choice.date, date, source) ||
      choice.call === shift ||
      enclosingFunction(choice.call) !== shiftFn ||
      inOppositeBranches(choice.call, shift)
    ) {
      return false;
    }
    const isBefore = choice.call.range[0] < shift.range[0];
    switch (direction) {
      case "before":
        return isBefore && choice.isCommon;
      case "after":
        return !isBefore && !comesTooLate(choice, shift);
      case "both":
        return isBefore ? choice.isCommon : !comesTooLate(choice, shift);
    }
  });
}

// Whether the code shows that the date holds a day every month has, or (when same target) repairs it.
function hasCommonDay(node: Node, search: Search, allowPostRepair: boolean): boolean {
  const { source } = search;
  const value = unwrapChain(node);
  const follow = (next: Node | undefined): boolean => next !== undefined && hasCommonDay(next, search, allowPostRepair);
  if (hasChosenDay(value, search, allowPostRepair ? "both" : "before")) return true;
  switch (value.type) {
    case "Identifier":
      return bindingHasCommonDay(value, search, allowPostRepair);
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

// Whether the code shows that a date moved by whole years is statically not in February.
function hasNonFebruaryMonth(node: Node, search: Search): boolean {
  const { source } = search;
  const value = unwrapChain(node);
  const follow = (next: Node | undefined): boolean => next !== undefined && hasNonFebruaryMonth(next, search);
  if (hasEarlierNonFebChoice(value, search)) return true;
  switch (value.type) {
    case "Identifier":
      return bindingHasNonFebruaryMonth(value, search);
    case "ConditionalExpression":
      return follow(value.consequent) && follow(value.alternate);
    case "NewExpression":
      if (!isGlobalName(source, value.callee, DATE)) return false;
      return value.arguments.length > 1
        ? isNonFebruaryMonth(value.arguments[1], source) && isInMonthDay(value.arguments[2], source)
        : follow(value.arguments[0]);
    case "CallExpression": {
      const call = methodCall(value);
      if (call?.name === "UTC" && isGlobalName(source, call.receiver, DATE)) {
        return isNonFebruaryMonth(call.args[1], source) && isInMonthDay(call.args[2], source);
      }
      return false;
    }
    case "Literal":
    case "TemplateLiteral":
      return NON_FEB_DATE_TEXT.test(source.getText(value));
    default:
      return false;
  }
}

function bindingHasNonFebruaryMonth(identifier: Identifier, search: Search): boolean {
  const { source, seen } = search;
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || seen.has(variable)) return false;
  seen.add(variable);
  const declaration = variable.defs[0]?.node;
  const initial = declaration?.type === "VariableDeclarator" ? declaration.init : null;
  return initial !== null && hasNonFebruaryMonth(initial, search);
}

function hasEarlierNonFebChoice(date: Node, { source, nonFebChoices, shift }: Search): boolean {
  const shiftFn = enclosingFunction(shift);
  return nonFebChoices.some(
    (choice) =>
      isSameDate(choice.date, date, source) &&
      choice.call !== shift &&
      choice.call.range[0] < shift.range[0] &&
      enclosingFunction(choice.call) === shiftFn &&
      !inOppositeBranches(choice.call, shift),
  );
}

function namesMonthStart(name: string): boolean {
  return MONTH_NAME.test(name) || MONTH_START_NAME.test(name);
}

// The same question for a name: what it is called, what it starts with and what is assigned to it.
function bindingHasCommonDay(identifier: Identifier, search: Search, allowPostRepair: boolean): boolean {
  const { source, seen } = search;
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null) return namesMonthStart(identifier.name);
  if (seen.has(variable)) return false;
  seen.add(variable);
  const declaration = variable.defs[0]?.node;
  const initial = declaration?.type === "VariableDeclarator" ? declaration.init : stateOfUpdater(variable, source);
  // `const month = new Date()` still holds today's day.
  const isNamed = initial?.type !== "NewExpression" && namesMonthStart(identifier.name);
  if (isNamed || (initial !== null && hasCommonDay(initial, search, allowPostRepair))) return true;
  return variable.references.some((reference) => {
    const assignment = parentOf(reference.identifier);
    return assignment?.type === "AssignmentExpression" && assignment.left === reference.identifier && hasCommonDay(assignment.right, search, allowPostRepair);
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

// Without a day, `new Date(year, month)` is the first of the month; `Math.min(day, 28)` is also safe.
function isCommonDay(day: Node | undefined, source: SourceCode): boolean {
  if (day === undefined) return true;
  const resolved = behindConstants(day, source);
  const value = staticValue(resolved)?.value;
  if (typeof value === "number" && value >= 1 && value <= LAST_COMMON_DAY) return true;
  const call = methodCall(resolved);
  return call !== null && call.name === "min" && isGlobalName(source, call.receiver, MATH) &&
    call.args.some((arg) => {
      const bound = staticValue(behindConstants(arg, source))?.value;
      return typeof bound === "number" && bound >= 1 && bound <= LAST_COMMON_DAY;
    });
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
    docs: { description: "Keep a date that is moved by months or years inside the intended month.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      overflow:
        "This keeps the day of the month, and a day that the new month lacks runs into the next one: one month before 31 March 2026 becomes 3 March. Go back to the last day of the intended month with `if (date.{{getDay}}() !== day) date.{{setDay}}(0)`, or pass day 1 if only the month matters.",
      yearOverflow:
        "This keeps the day of the month across a year change, so a leap day overflows into March in a non-leap year. Go back to the last day of February when the day changed with `if (date.{{getDay}}() !== day) date.{{setDay}}(0)`, or pass a fixed day if only the year matters.",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    let candidates: Candidate[] = [];
    let choices: DayChoice[] = [];
    let nonFebChoices: NonFebChoice[] = [];

    function isDateReceiver(receiver: Node, shiftedDate: Node): boolean {
      if (isSameDate(shiftedDate, receiver, source)) return true;
      const resolved = behindConstants(receiver, source);
      return resolved.type === "NewExpression" && isGlobalName(source, resolved.callee, DATE);
    }

    function sameMonthDate(month: Node | undefined, fallback: Node | null): Node | null {
      if (month === undefined) return fallback;
      const offset = getterOffset(month, GET_MONTH, true, source);
      return offset !== null && offset.delta === 0 && !offset.hasWholeYears ? offset.date : null;
    }

    // `new Date(year, month - 1, date.getDate())` and `new Date(year + 1, date.getMonth(), date.getDate())`, also in `Date.UTC`.
    function checkParts(node: ESTree.CallExpression | ESTree.NewExpression, isUtc: boolean): void {
      const [year, month, day] = node.arguments;
      const kept = day === undefined ? null : keptDay(day, source);
      if (month === undefined || kept === null) return;
      const monthMove = movedMonth(month, source);
      if (monthMove !== null) {
        if (monthMove.kind === "year" && kept.subtracted) return;
        candidates.push({
          node,
          dayDate: kept.date,
          targetDate: resultOf(node),
          monthDate: monthMove.kind === "year" ? monthMove.date : null,
          isUtc,
          kind: monthMove.kind,
        });
        return;
      }
      if (year !== undefined && !kept.subtracted && !isNonFebruaryMonth(month, source) && movedYear(year, source) !== null) {
        candidates.push({ node, dayDate: kept.date, targetDate: resultOf(node), monthDate: sameMonthDate(month, null), isUtc, kind: "year" });
      }
    }

    function checkMonthSetter(node: ESTree.CallExpression, { receiver, name, args: [month, day] }: NonNullable<ReturnType<typeof methodCall>>): void {
      if (month === undefined) return;
      const kept = day === undefined ? null : keptDay(day, source);
      if (day !== undefined && kept === null) return;
      const shift = movedMonth(month, source);
      if (shift === null || !isDateReceiver(receiver, shift.date) || (shift.kind === "year" && kept?.subtracted === true)) return;
      candidates.push({
        node,
        dayDate: kept === null ? receiver : kept.date,
        targetDate: receiver,
        monthDate: shift.kind === "year" ? shift.date : null,
        isUtc: name === "setUTCMonth",
        kind: shift.kind,
      });
    }

    function checkYearSetter(node: ESTree.CallExpression, { receiver, name, args: [year, month, day] }: NonNullable<ReturnType<typeof methodCall>>): void {
      if (year === undefined) return;
      const kept = day === undefined ? null : keptDay(day, source);
      if (day !== undefined && kept === null) return;
      const isUtc = name === "setUTCFullYear";
      const dayDate = kept === null ? receiver : kept.date;
      const monthMove = month === undefined ? null : movedMonth(month, source);
      if (monthMove !== null && isDateReceiver(receiver, monthMove.date)) {
        if (monthMove.kind === "year" && kept?.subtracted === true) return;
        candidates.push({ node, dayDate, targetDate: receiver, monthDate: monthMove.kind === "year" ? monthMove.date : null, isUtc, kind: monthMove.kind });
        return;
      }
      const yearMove = movedYear(year, source);
      if (yearMove !== null && kept?.subtracted !== true && !isNonFebruaryMonth(month, source) && isDateReceiver(receiver, yearMove.date)) {
        candidates.push({ node, dayDate, targetDate: receiver, monthDate: sameMonthDate(month, receiver), isUtc, kind: "year" });
      }
    }

    return {
      before() {
        source = context.sourceCode;
        candidates = [];
        choices = [];
        nonFebChoices = [];
        const file = { filename: context.filename, cwd: context.cwd };
        return DATE_READ.test(source.text) && !isTestFile(file) && !isStoryFile(file) && !isGeneratedFile(file, source.text);
      },
      NewExpression(node) {
        if (isGlobalName(source, node.callee, DATE)) checkParts(node, false);
      },
      CallExpression(node) {
        const call = methodCall(node);
        if (call === null) return;
        if (call.name === "UTC" && isGlobalName(source, call.receiver, DATE)) checkParts(node, true);
        if (SET_MONTH.test(call.name)) checkMonthSetter(node, call);
        else if (SET_FULL_YEAR.test(call.name)) checkYearSetter(node, call);
        const choice = dayChoice(node, source);
        if (choice !== null) choices.push(choice);
        const nonFeb = nonFebChoice(node, source);
        if (nonFeb !== null) nonFebChoices.push(nonFeb);
      },
      "Program:exit"() {
        for (const { node, dayDate, targetDate, monthDate, isUtc, kind } of candidates) {
          const search = { source, choices, nonFebChoices, shift: node, seen: new Set<TsVariable>() };
          const sameTarget = targetDate !== null && isSameDate(dayDate, targetDate, source);
          if (
            hasCommonDay(dayDate, search, sameTarget) ||
            (targetDate !== null && hasChosenDay(targetDate, search, "after")) ||
            (kind === "year" && monthDate !== null && hasNonFebruaryMonth(monthDate, { ...search, seen: new Set<TsVariable>() }))
          ) {
            continue;
          }
          context.report({
            node,
            messageId: kind === "year" ? "yearOverflow" : "overflow",
            data: isUtc ? { getDay: "getUTCDate", setDay: "setUTCDate" } : { getDay: "getDate", setDay: "setDate" },
          });
        }
      },
    };
  },
});
