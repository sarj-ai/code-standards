/**
 * @fileoverview no-utc-date-as-today — do not use the UTC date of `toISOString()` as today's calendar date.
 *
 * Syntactic, from each place that cuts the day out of an ISO string. Backwards: the date must be now, or a
 * day before or after; any other shift may be a time zone added by hand. Forwards: the day must reach a sentence,
 * a field, a state default or an order comparison, and no use may show that its counterpart is in UTC too.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString, staticValue } from "../utils/static-string.js";

const NAME = "no-utc-date-as-today";
const DAY_MS = 86_400_000;
const SIGNS: ReadonlyMap<string, number> = new Map([["+", 1], ["-", -1]]);
/** How many constants, operators and wrappers are followed in each direction. */
const MAX_DEPTH = 8;

const SAMPLE_FILE = /[/._-](?:seed|mock|fixture)/iu;
/** The word UTC, but not the letters in `outcome` or an offset such as `UTC+3`. */
const UTC_WORD = /(?<![A-Za-z])utc|Utc|(?<![A-Z])UTC(?!\s*[+-]\s*\d)/u;
/** A field or attribute that nobody reads as a date. */
const LABEL_NAME = /^(?:id|key|lastmod|lastModified)$|(?:_key|Key)$|^data-/u;
const LOOKUP_METHOD = /^(?:get|has|delete|includes|indexOf|startsWith)$/u;

/** What a use says about the day: people read it as a date, its counterpart is a UTC day, or nothing. */
type Use = "date" | "utc" | "other";

/** `seen` holds the names that were followed: a function that calls itself would be followed again and again. */
type Search = Readonly<{ source: SourceCode; seen: Set<TsVariable> }>;

function methodCall(node: Node | null) {
  const call = node === null ? null : unwrapExpression(node);
  const callee = call?.type === "CallExpression" ? unwrapExpression(call.callee) : null;
  if (call?.type !== "CallExpression" || callee?.type !== "MemberExpression") return null;
  return { receiver: callee.object, name: getPropertyName(callee), args: call.arguments };
}

/** The value behind constants, or `null` when a name says UTC or a setter changes the date. */
function resolve(node: Node, source: SourceCode): Node | null {
  let value = unwrapChain(node);
  for (let depth = 0; value.type === "Identifier" && depth < MAX_DEPTH; depth++) {
    const variable = findVariable(source.getScope(value), value.name);
    if (UTC_WORD.test(value.name) || variable?.references.some(({ identifier }) => isChanged(identifier))) return null;
    const initial = stableConstInitializer(source, value);
    if (initial === null) return value;
    value = unwrapChain(initial.value);
  }
  return value;
}

/** `now.setHours(...)`. */
function isChanged({ parent }: Node): boolean {
  return parent?.type === "MemberExpression" && getPropertyName(parent)?.startsWith("set") === true;
}

/** How many milliseconds a date or timestamp is away from now, or `NaN` when it is not counted from now. */
function shiftFromNow(node: Node, source: SourceCode, depth = 0): number {
  const value = depth > MAX_DEPTH ? null : resolve(node, source);
  switch (value?.type) {
    case "NewExpression": {
      if (!isGlobalDate(value.callee, source) || value.arguments.length > 1) return Number.NaN;
      const [argument] = value.arguments;
      return argument === undefined ? 0 : shiftFromNow(argument, source, depth + 1);
    }
    case "Identifier": {
      const initial = defaultOf(findVariable(source.getScope(value), value.name));
      return initial !== null && shiftFromNow(initial, source, depth + 1) === 0 ? 0 : Number.NaN;
    }
    case "LogicalExpression":
      return shiftFromNow(value.right, source, depth + 1);
    case "BinaryExpression":
      return shiftFromNow(value.left, source, depth + 1) + (SIGNS.get(value.operator) ?? Number.NaN) * productOf(value.right, source, depth + 1);
    case "CallExpression": {
      const call = methodCall(value);
      if (call?.name === "now") return isGlobalDate(call.receiver, source) ? 0 : Number.NaN;
      return call?.name === "getTime" ? shiftFromNow(call.receiver, source, depth + 1) : Number.NaN;
    }
    default:
      return Number.NaN;
  }
}

/** `new Date()` in the parameter `now = new Date()`. */
function defaultOf(variable: TsVariable | null): Node | null {
  const pattern = variable?.defs[0]?.name.parent;
  return variable !== null && pattern?.type === "AssignmentPattern" && stableValueBinding(variable) ? pattern.right : null;
}

function isGlobalDate(node: Node, source: SourceCode): boolean {
  return node.type === "Identifier" && node.name === "Date" && !hasLocalValueBinding(source, node);
}

/** The source of the date that a moved date is counted from: `now` in `new Date(now.getTime() - DAY)`. */
function baseOf(date: Node, source: SourceCode): string {
  let base: Node | undefined = date;
  while (base !== undefined && shiftFromNow(base, source) !== 0) {
    const value = resolve(base, source);
    base = value?.type === "BinaryExpression" ? value.left : value?.type === "NewExpression" ? value.arguments[0] : undefined;
  }
  const call = methodCall(base ?? null);
  return base === undefined || call?.name === "now" ? "new Date()" : source.getText(call?.name === "getTime" ? call.receiver : base);
}

/** The value of a number, a constant or a product such as `24 * HOUR`. */
function productOf(node: Node, source: SourceCode, depth = 0): number {
  const value = depth > MAX_DEPTH ? null : resolve(node, source);
  if (value?.type === "BinaryExpression" && value.operator === "*") {
    return productOf(value.left, source, depth + 1) * productOf(value.right, source, depth + 1);
  }
  const constant = staticValue(value)?.value;
  return typeof constant === "number" ? constant : Number.NaN;
}

/** The text in `text.slice(0, 10)` or `text.split("T")[0]`. */
function textCutToDay(node: Node, source: SourceCode): Node | null {
  if (node.type === "MemberExpression") {
    const split = getPropertyName(node) === "0" ? methodCall(node.object) : null;
    return split?.name === "split" && staticString(split.args[0]) === "T" ? split.receiver : null;
  }
  const cut = methodCall(node);
  const [start, end] = cut?.args ?? [];
  if (cut === null || (cut.name !== "slice" && cut.name !== "substring") || start === undefined || end === undefined) return null;
  return productOf(start, source) === 0 && productOf(end, source) === 10 ? cut.receiver : null;
}

/** A name or a comment says UTC, or `iso.slice(11, 16)` takes the time of the same moment. */
function isUtcOnPurpose(node: Node, iso: Node, source: SourceCode): boolean {
  const variable = iso.type === "Identifier" ? findVariable(source.getScope(iso), iso.name) : null;
  const isCutToTime = variable?.references.some(({ identifier }) => /^\w+\.(?:slice|substring)\(11\b/u.test(source.getText(identifier, 0, 14)));
  return isCutToTime === true || isInsideUtcName(node) || source.getAllComments().some((comment) =>
    [0, 1].includes(node.loc.start.line - comment.loc.end.line) && UTC_WORD.test(comment.value));
}

function isInsideUtcName(node: Node): boolean {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    const named = current.type === "VariableDeclarator" || current.type === "FunctionDeclaration" ? current.id : null;
    const name = named?.type === "Identifier" ? named.name : getPropertyName(current);
    if (name !== null && UTC_WORD.test(name)) return true;
  }
  return false;
}

/** Follow an expression that holds the day to the place that uses it. */
function useOf(node: Node, search: Search, depth = 0): Use {
  const value = outerExpression(node);
  const { parent } = value;
  if (parent === null || depth > MAX_DEPTH) return "other";
  switch (parent.type) {
    case "TemplateLiteral":
      return textUse(parent, value);
    case "LogicalExpression":
    case "ArrayExpression":
      return useOf(parent, search, depth + 1);
    case "ConditionalExpression":
      return parent.test === value ? "other" : useOf(parent, search, depth + 1);
    case "BinaryExpression":
      return comparisonUse(parent.operator, parent.left === value ? parent.right : parent.left, search.source);
    case "Property":
      return parent.value === value ? fieldUse(parent) : "other";
    case "JSXExpressionContainer":
      return isDateAttribute(parentOf(parent)) ? "date" : "other";
    case "MemberExpression":
      return parent.property === value ? "utc" : "other";
    case "VariableDeclarator":
      return bindingUse(parent.id, search, depth + 1);
    case "AssignmentPattern":
      return bindingUse(parent.left, search, depth + 1);
    case "ArrowFunctionExpression":
      return stateUse(parentOf(parent), search, depth + 1);
    case "CallExpression":
      return argumentUse(parent, value, search, depth + 1);
    default:
      return "other";
  }
}

/** `{ from: day, timezone: "UTC" }` says that the day is meant in UTC. */
function fieldUse(field: Node): Use {
  const object = parentOf(field);
  if (object?.type === "ObjectExpression" && object.properties.some((item) => item.type === "Property" && UTC_WORD.test(staticString(item.value) ?? ""))) return "utc";
  return LABEL_NAME.test(getPropertyName(field) ?? "") ? "other" : "date";
}

function isDateAttribute(attribute: Node | null): boolean {
  return attribute?.type === "JSXAttribute" && attribute.name.type === "JSXIdentifier" && !LABEL_NAME.test(attribute.name.name);
}

/** A sentence has the day on its own between words: not in a file name, a path, a key or SQL. */
function textUse(template: ESTree.TemplateLiteral, day: Node): Use {
  const index = template.expressions.findIndex((expression) => expression === day);
  const texts = template.quasis.map((quasi) => quasi.value.raw);
  const before = texts.slice(0, index + 1).join("_");
  const after = texts.slice(index + 1).join("_");
  const text = before + after;
  if (/^T[\d:.]+Z/u.test(after) || UTC_WORD.test(text)) return "utc";
  const isName = /[\w/=-]$/u.test(before) || /^(?:[\w/=-]|\.\w)/u.test(after) || !/\s/u.test(text) || !/\p{L}{2}/u.test(text);
  const isSql = parentOf(template)?.type === "TaggedTemplateExpression" || /\b(?:SELECT|INSERT|UPDATE|DELETE|VALUES|WHERE)\b/u.test(text);
  return isName || isSql ? "other" : "date";
}

function comparisonUse(operator: ESTree.BinaryExpression["operator"], other: Node, source: SourceCode): Use {
  if (/^[!=]==?$/u.test(operator)) return "utc";
  if (!/^[<>]=?$/u.test(operator)) return "other";
  const side = unwrapExpression(other);
  const value = resolve(side.type === "LogicalExpression" ? side.left : side, source);
  return value !== null && textCutToDay(value, source) !== null ? "utc" : "date";
}

/** A function of the same file is followed; a lookup shows that the other days are in UTC too. */
function argumentUse(call: ESTree.CallExpression, day: Node, search: Search, depth: number): Use {
  if (LOOKUP_METHOD.test(methodCall(call)?.name ?? "")) return "utc";
  const target = call.callee.type === "Identifier" ? stableFunctionDeclaration(search.source, call.callee) : null;
  const parameter = target?.params[call.arguments.findIndex((argument) => argument === day)];
  return parameter === undefined ? stateUse(call, search, depth) : bindingUse(parameter, search, depth);
}

/** `useState(day)` and `useState(() => day)` show the day, unless the state is compared with UTC days. */
function stateUse(call: Node | null, search: Search, depth: number): Use {
  if (call?.type !== "CallExpression" || call.callee.type !== "Identifier" || call.callee.name !== "useState") return "other";
  const declarator = parentOf(call);
  const state = declarator?.type === "VariableDeclarator" && declarator.id.type === "ArrayPattern" ? declarator.id.elements[0] : null;
  return state != null && bindingUse(state, search, depth) === "utc" ? "utc" : "date";
}

/** All uses of a name together: one that shows a UTC counterpart decides, because changing the day alone would break it. */
function bindingUse(name: Node, search: Search, depth: number): Use {
  const variable = name.type === "Identifier" ? findVariable(search.source.getScope(name), name.name) : null;
  if (variable === null || search.seen.has(variable) || !stableValueBinding(variable)) return "other";
  search.seen.add(variable);
  const uses = variable.references.map(({ identifier }) => isInsideUtcName(identifier) ? "utc" : useOf(identifier, search, depth));
  if (uses.includes("utc")) return "utc";
  return uses.includes("date") ? "date" : "other";
}

const FORMAT = 'new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Riyadh", year: "numeric", month: "2-digit", day: "2-digit" })';

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not read today's date from toISOString, which is in UTC.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      today:
        `This is today's date in UTC: from 00:00 to 03:00 in Riyadh it is still yesterday's date. Name the zone: \`${FORMAT}.format({{now}})\`. If you mean UTC, write \`timeZone: "UTC"\`.`,
      moved:
        `This date is counted from today in UTC: from 00:00 to 03:00 in Riyadh it is a day behind. Get today's date first: \`const today = ${FORMAT}.format({{now}})\`. ` +
        `Then move it: \`new Date(Date.parse(today) {{sign}} 86_400_000).toISOString().slice(0, 10)\`. If you mean UTC, write \`timeZone: "UTC"\`.`,
    },
  },
  createOnce(context) {
    const check = (node: Node): void => {
      const source = context.sourceCode;
      const text = textCutToDay(node, source);
      const iso = text === null ? null : methodCall(resolve(text, source));
      if (text === null || iso?.name !== "toISOString") return;
      const shift = shiftFromNow(iso.receiver, source);
      if ((shift !== 0 && Math.abs(shift) !== DAY_MS) || isUtcOnPurpose(node, text, source) ||
        useOf(node, { source, seen: new Set() }) !== "date") return;
      const data = { now: baseOf(iso.receiver, source), sign: shift < 0 ? "-" : "+" };
      context.report({ node, messageId: shift === 0 ? "today" : "moved", data });
    };
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        const { text } = context.sourceCode;
        return text.includes("toISOString") && !isTestFile(path) && !isStoryFile(path) && !isScriptFile(path) &&
          !SAMPLE_FILE.test(scopedFilename(path)) && !isGeneratedFile(path, text);
      },
      CallExpression: check,
      MemberExpression: check,
    };
  },
});
