/**
 * @fileoverview no-server-local-time — code that runs only on a server must name the time zone of a date.
 *
 * A server has its own time zone, usually UTC. A date formatted there without `timeZone`, or a clock read with
 * `getHours()`, is the server's hour and day, not the reader's.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName, isIntl, neverFormats } from "../utils/intl.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-server-local-time";
/** How many constants, fallbacks and wrappers are followed to the start of a date. */
const MAX_DEPTH = 8;

const LOCAL_TIME_TEXT = /\btoLocale(?:Date|Time)?String\b|\bDateTimeFormat\b|\.(?:get(?:Hours|Day|Date|Month|FullYear)|setHours)\b/u;
/** A route handler, or a file in a `server` folder. */
const SERVER_FILE = /(?:^|\/)app\/(?:.*\/)?route\.[jt]sx?$|\/server\//u;
/** Modules that a browser bundle cannot use. */
const SERVER_MODULE = /^(?:server-only|next\/(?:headers|server)|hono|express|fastify|cloudflare:.+)$/u;
const DATE_FORMAT_METHOD = /^toLocale(?:Date|Time)String$/u;
const CLOCK_METHOD = /^(?:get(?:Hours|Day|Date|Month|FullYear)|setHours)$/u;
const DATE_OPTION = /^(?:dateStyle|timeStyle|weekday|era|year|month|day|dayPeriod|hour|minute|second|hour12|hourCycle)$/u;
/** A date moved by hand, such as `Date.now() + RIYADH_OFFSET_MS`. */
const ZONE_SHIFT = /offset|time_?zone|riyadh|ksa|utc/iu;

/** A date and a time without `Z` or an offset: "2026-12-31T12:00" or `${day}T${time}`. */
const LOCAL_TEXT = /^[`"'].*(?:[T ]|\}T)(?:[\d:.]|\$\{[^}]*\})+[`"']$/u;

const DATE: ReadonlySet<string> = new Set(["Date"]);
const UNDEFINED: ReadonlySet<string> = new Set(["undefined"]);

function isServerModule(filename: string, program: ESTree.Program): boolean {
  const directives = program.body.map((statement) => statement.type === "ExpressionStatement" ? statement.directive : null);
  if (directives.includes("use client")) return false;
  return SERVER_FILE.test(filename) || directives.includes("use server") || program.body.some((statement) =>
    statement.type === "ImportDeclaration" && SERVER_MODULE.test(statement.source.value) && !importsOnlyTypes(statement));
}

function importsOnlyTypes({ importKind, specifiers }: ESTree.ImportDeclaration): boolean {
  return importKind === "type" || (specifiers.length > 0 &&
    specifiers.every((specifier) => specifier.type === "ImportSpecifier" && specifier.importKind === "type"));
}

/** The value behind constants. */
function resolve(node: Node, source: SourceCode): Node {
  let value = unwrapChain(node);
  for (let depth = 0; value.type === "Identifier" && depth < MAX_DEPTH; depth++) {
    const initial = stableConstInitializer(source, value);
    if (initial === null) return value;
    value = unwrapChain(initial.value);
  }
  return value;
}

/** Whether options are known to name no time zone. Options from elsewhere are trusted. */
function namesNoZone(source: SourceCode, options: Node | undefined): boolean {
  if (options === undefined) return true;
  // `options.timeZone = zone` can follow the object.
  const variable = options.type === "Identifier" ? findVariable(source.getScope(options), options.name) : null;
  if (variable?.references.some(({ identifier }) => parentOf(identifier)?.type === "MemberExpression") === true) return false;
  const value = resolve(options, source);
  if (value.type !== "ObjectExpression") return isGlobalName(source, value, UNDEFINED);
  return value.properties.every((property) => property.type === "Property" && !property.computed && getPropertyName(property) !== "timeZone");
}

function newDate(source: SourceCode, node: Node): ESTree.NewExpression | null {
  const value = resolve(node, source);
  return value.type === "NewExpression" && isGlobalName(source, value.callee, DATE) ? value : null;
}

/**
 * `new Date(2026, 11, 31)` and `new Date(`${day}T12:00:00`)` are read in the server's zone too, so the zones cancel
 * out. A date shifted by an offset already holds the reader's time.
 */
function holdsLocalTime(node: Node, source: SourceCode, depth = 0): boolean {
  const date = depth > MAX_DEPTH ? null : newDate(source, initialValue(node, source));
  const [first] = date?.arguments ?? [];
  if (date === null || first === undefined) return false;
  if (date.arguments.length > 1) return true;
  const value = initialValue(first, source);
  if (value.type === "BinaryExpression") return ZONE_SHIFT.test(source.getText(value));
  return LOCAL_TEXT.test(source.getText(value)) || holdsLocalTime(value, source, depth + 1);
}

/** The first value of a name, also of a `let`. */
function initialValue(node: Node, source: SourceCode): Node {
  const value = resolve(node, source);
  const declaration = value.type === "Identifier" ? findVariable(source.getScope(value), value.name)?.defs[0]?.node : undefined;
  return declaration?.type === "VariableDeclarator" && declaration.init !== null ? unwrapChain(declaration.init) : value;
}

/** Whether every use of a formatter is `format(new Date(2026, month, 1))`, as for a list of month names. */
function formatsLocalTimeOnly(formatter: Node, source: SourceCode): boolean {
  const owner = parentOf(outerExpression(formatter));
  const uses = owner?.type === "VariableDeclarator"
    ? source.getDeclaredVariables(owner).flatMap((variable) => variable.references.filter((reference) => reference.init !== true).map(({ identifier }) => identifier))
    : [formatter];
  return uses.length > 0 && uses.every((use) => {
    const member = parentOf(outerExpression(use));
    const call = member?.type === "MemberExpression" ? parentOf(member) : null;
    const date = call?.type === "CallExpression" && call.callee === member ? call.arguments[0] : undefined;
    return date !== undefined && holdsLocalTime(date, source);
  });
}

function formatsDate(source: SourceCode, name: string, receiver: Node, options: Node | undefined): boolean {
  if (holdsLocalTime(receiver, source)) return false;
  if (DATE_FORMAT_METHOD.test(name)) return true;
  if (name !== "toLocaleString") return false;
  const value = options === undefined ? null : resolve(options, source);
  return newDate(source, receiver) !== null || (value?.type === "ObjectExpression" &&
    value.properties.some((property) => DATE_OPTION.test(getPropertyName(property) ?? "")));
}

/** Whether a date or timestamp is counted from the current moment, without a time zone added by hand. */
function isFromNow(node: Node, source: SourceCode, depth = 0): boolean {
  if (depth > MAX_DEPTH) return false;
  const value = resolve(node, source);
  const follow = (next: Node): boolean => isFromNow(next, source, depth + 1);
  switch (value.type) {
    case "Identifier": {
      const variable = findVariable(source.getScope(value), value.name);
      const definition = variable?.defs[0]?.name.parent;
      if (variable === null || !stableValueBinding(variable)) return false;
      if (definition?.type === "VariableDeclarator") return definition.id.type === "Identifier" && definition.init !== null && follow(definition.init);
      return definition?.type === "AssignmentPattern" && follow(definition.right);
    }
    case "LogicalExpression":
      return follow(value.left) || follow(value.right);
    case "ConditionalExpression":
      return follow(value.consequent) || follow(value.alternate);
    case "BinaryExpression":
      return (value.operator === "+" || value.operator === "-") && !ZONE_SHIFT.test(source.getText(value.right)) && follow(value.left);
    case "NewExpression": {
      const [first] = value.arguments;
      return newDate(source, value) !== null && value.arguments.length < 2 && (first === undefined || follow(first));
    }
    case "CallExpression": {
      const callee = unwrapExpression(value.callee);
      if (callee.type !== "MemberExpression") return false;
      const name = getPropertyName(callee);
      return name === "getTime" ? follow(callee.object) : name === "now" && isGlobalName(source, callee.object, DATE);
    }
    default:
      return false;
  }
}

/** `date.setDate(date.getDate() - 7)` moves a date by whole days and shows no calendar part. */
function movesDate(part: Node, setter: string, source: SourceCode): boolean {
  let value = outerExpression(part);
  let parent = parentOf(value);
  while (parent?.type === "BinaryExpression") {
    value = outerExpression(parent);
    parent = parentOf(value);
  }
  if (parent?.type === "VariableDeclarator") {
    const reads = source.getDeclaredVariables(parent).flatMap((variable) => variable.references.filter((reference) => reference.init !== true));
    return reads.length > 0 && reads.every(({ identifier }) => parentOf(identifier) !== parent && movesDate(identifier, setter, source));
  }
  const callee = parent?.type === "CallExpression" && parent.arguments[0] === value ? unwrapExpression(parent.callee) : null;
  return callee?.type === "MemberExpression" && getPropertyName(callee) === setter;
}

function statementOf(node: Node): Node | null {
  let current = parentOf(node);
  while (current !== null && !/(?:Statement|Declaration)$/u.test(current.type)) current = parentOf(current);
  return current;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Name the time zone when server code formats a date or reads the clock.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      format:
        "`{{name}}` without `timeZone` uses the server's own zone, usually UTC: in Riyadh the time is three hours behind, and until 03:00 the date is yesterday's. Pass the reader's zone, such as `timeZone: \"Asia/Riyadh\"`, or `timeZone: \"UTC\"` if you mean UTC.",
      clock:
        "`{{name}}()` uses the server's own zone, usually UTC: in Riyadh it is three hours later, and until 03:00 already the next day. Work with the reader's zone through `Intl.DateTimeFormat` and its `timeZone`, or call `{{utcName}}()` if you mean UTC.",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    /** The last statement reported for each date: `getMonth()` beside `getFullYear()` is one mistake. */
    const reported = new Map<Node, Node | null>();

    function checkFormatter(node: ESTree.CallExpression | ESTree.NewExpression, callee: ESTree.MemberExpression): void {
      if (getPropertyName(callee) !== "DateTimeFormat" || !isIntl(source, callee.object) ||
        !namesNoZone(source, node.arguments[1]) || neverFormats(source, node) || formatsLocalTimeOnly(node, source)) return;
      context.report({ node, messageId: "format", data: { name: "Intl.DateTimeFormat" } });
    }

    function checkClock(node: ESTree.CallExpression, receiver: Node, name: string): void {
      const value = resolve(receiver, source);
      const date = (value.type === "Identifier" ? findVariable(source.getScope(value), value.name)?.defs[0]?.name : null) ?? value;
      // `date.setHours(date.getHours() + 1)` only moves the date too.
      const isMove = movesDate(node, name.replace(/^get/u, "set"), source) || node.arguments.some((argument) => /\.getHours\(/u.test(source.getText(argument)));
      if (isMove || reported.get(date) === statementOf(node) || !isFromNow(value, source)) return;
      reported.set(date, statementOf(node));
      context.report({ node, messageId: "clock", data: { name, utcName: name.replace(/^[gs]et/u, "$&UTC") } });
    }

    return {
      before() {
        source = context.sourceCode;
        reported.clear();
        if (!LOCAL_TIME_TEXT.test(source.text)) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return isServerModule(scopedFilename(file), source.ast) && !isTestFile(file) && !isStoryFile(file) && !isScriptFile(file) &&
          !isGeneratedFile(file, source.text);
      },
      NewExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type === "MemberExpression") checkFormatter(node, callee);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || node.arguments.some((argument) => argument.type === "SpreadElement")) return;
        checkFormatter(node, callee);
        const name = getPropertyName(callee);
        if (name === null) return;
        if (CLOCK_METHOD.test(name)) checkClock(node, callee.object, name);
        else if (formatsDate(source, name, callee.object, node.arguments[1]) && namesNoZone(source, node.arguments[1])) {
          context.report({ node, messageId: "format", data: { name } });
        }
      },
    };
  },
});
