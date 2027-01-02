/**
 * @fileoverview require-time-unit-in-name — Put the unit in the name of a numeric time span.
 *
 * The TypeScript twin of the unnamed constants in the Python rule `prefer-semantic-temporal-types`.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { isErasedExpression, parentOf } from "../utils/ast.js";
import { splitIdentifier } from "../utils/comments.js";
import { docsUrl } from "../utils/docs-url.js";
import { isSecondsValue } from "../utils/is-seconds-value.js";
import { isWireProperty } from "../utils/is-wire-property.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { nativeTimerDelay } from "./_native-timer-delay.js";
import { zodFactory, zodNumberKeys } from "./_zod-schema.js";

const NAME = "require-time-unit-in-name";
/** Shorter names, such as `t`, are a style of their own. */
const SHORTEST_WORD = 3;

const SPANS: ReadonlySet<string> = new Set([
  "backoff", "cooldown", "deadline", "debounce", "delay", "duration", "grace", "throttle", "timeout", "ttl",
]);
/** What happens once per interval, when it is no axis, page or turn. */
const REPEATED: ReadonlySet<string> = new Set([
  "check", "debounce", "dedupe", "deduping", "heartbeat", "ping", "poll", "polling", "refetch", "refresh", "retry", "sample",
]);
const OTHER_MEANING: ReadonlySet<string> = new Set([
  // The unit is there.
  "s", "sec", "secs", "second", "seconds", "ms", "msec", "msecs", "millisec", "millisecs", "micros", "millis", "millisecond", "milliseconds", "us", "usec", "microsecond",
  "microseconds", "ns", "nanos", "nanosecond", "nanoseconds", "mins", "minute", "minutes", "h", "hr", "hrs", "hour", "hours",
  "day", "days", "week", "weeks", "month", "months", "year", "years",
  // A count.
  "attempts", "beats", "blocks", "factor", "fraction", "frame", "frames", "hops", "multicast", "multiplier", "per",
  "ratio", "retries", "samples", "share", "steps", "tick", "ticks", "tokens", "turns",
  // An exit code or a status.
  "code", "err", "error", "exit", "status",
]);
/** Unix time, and the claims of a JSON Web Token, count seconds by definition. */
const DEFINED_IN_SECONDS = /unix|^(?:exp|iat|nbf)$|[a-z]secs?$/iu;
const TIMEOUT_STATUSES: ReadonlySet<number> = new Set([408, 504]);
/** Exports that Next.js and React Router look up by name. */
const FRAMEWORK_EXPORTS: ReadonlySet<string> = new Set(["maxDuration", "streamTimeout"]);
const STATED_UNIT =
  /\d\s?[smh]\b|\(s\)|(?:\b|\d)(?:m?secs?|seconds?|ms|[uµμ]s|(?:milli|micro|nano)s(?:econds?)?|mins?|minutes?|hrs?|hours?|days?|weeks?|months?|years?|beats|frames|hops|steps|ticks|factor|multiplier)\b/iu;
const COMMENT_LINE = /^\s*(?:\/\/|\/?\*)/u;
/** What may stand between a comment and the declaration it describes: more comment, or another constant of the group. */
const SAME_GROUP = /^\s*(?:\/\/|\/?\*|(?:export )?const \w+ = .*;$)/u;
const TYPE_MEMBER = /^\s*(?:readonly )?([\w$]+)\??: number\b/u;
const SNAKE_CASE = /[a-z\d]_[a-z\d]/u;

function hidesUnit(name: string): boolean {
  const words = splitIdentifier(name);
  const last = words.at(-1) ?? "";
  return (SPANS.has(last) || last === "interval" && REPEATED.has(words.at(-2) ?? "")) &&
    !words.some((word) => OTHER_MEANING.has(word));
}

// For a number whose unit is known any word is a time, such as `wait`, `speed` or `now`.
function saysNoUnit(name: string): boolean {
  return name.length >= SHORTEST_WORD && !splitIdentifier(name).some((word) => OTHER_MEANING.has(word));
}

/** A type such as `Milliseconds` would say the unit. */
function isPlainNumberType(type: Node | null | undefined): boolean {
  return type == null || type.type === "TSNumberKeyword" ||
    type.type === "TSTypeReference" && type.typeName.type === "Identifier" && type.typeName.name === "const";
}

function isPositiveNumber(input: Node | null): boolean {
  let value = input;
  while (value !== null && isErasedExpression(value)) {
    if ("typeAnnotation" in value && !isPlainNumberType(value.typeAnnotation)) return false;
    value = value.expression;
  }
  return value?.type === "Literal" && typeof value.value === "number" && value.value > 0 &&
    !TIMEOUT_STATUSES.has(value.value);
}

/** A plain number under a name that hides its unit. */
function isUnitless({ name, typeAnnotation }: ESTree.BindingIdentifier): boolean {
  return hidesUnit(name) && isPlainNumberType(typeAnnotation?.typeAnnotation);
}

/** Where the comments of a file state a unit. */
interface StatedUnits {
  /** Lines with such a comment, and the lines it describes. */
  readonly lines: ReadonlySet<number>;
  /** Members of types on those lines. */
  readonly members: ReadonlySet<string>;
  /** The comments themselves, by their last line. */
  readonly comments: ReadonlyMap<number, string>;
}

/** Whether a string or comment in the declaration, or a comment attached to it, says the unit. */
function statesUnit(owner: Node, name: string, source: SourceCode): boolean {
  const stated = statedUnits(source);
  if (stated.members.has(name)) return true;
  for (let row = owner.loc.start.line; row <= owner.loc.end.line; row++) if (stated.lines.has(row)) return true;
  if (source.getTokens(owner).some(({ type, value }) => (type === "String" || type === "Template") && STATED_UNIT.test(value))) return true;
  const signature = enclosingFunction(owner);
  const documentation = signature === null ? undefined : stated.comments.get(signature.loc.start.line - 1);
  return documentation?.split("@param").slice(1).some((text) => text.split(/[^\w$]+/u).includes(name)) ?? false;
}

/** By syntax tree, because Oxlint reuses one SourceCode for every file. */
const STATED_UNITS = new WeakMap<Node, StatedUnits>();

function statedUnits(source: SourceCode): StatedUnits {
  let stated = STATED_UNITS.get(source.ast);
  if (stated === undefined) {
    stated = readStatedUnits(source);
    STATED_UNITS.set(source.ast, stated);
  }
  return stated;
}

function readStatedUnits(source: SourceCode): StatedUnits {
  const stating = source.getAllComments().filter(({ value }) => STATED_UNIT.test(value));
  const lines = new Set<number>();
  for (const { loc: { start, end } } of stating) {
    if (COMMENT_LINE.test(source.lines[start.line - 1] ?? "")) {
      // A line that is in the set already led an earlier comment through the rest of this group.
      for (let row = end.line + 1; !lines.has(row); row++) {
        lines.add(row);
        if (!SAME_GROUP.test(source.lines[row - 1] ?? "")) break;
      }
    }
    lines.add(start.line);
  }
  const members = [...lines].flatMap((row) => TYPE_MEMBER.exec(source.lines[row - 1] ?? "")?.[1] ?? []);
  return { lines, members: new Set(members), comments: new Map(stating.map(({ value, loc }) => [loc.end.line, value])) };
}

function isFrameworkExport(name: string, declarator: Node): boolean {
  const declaration = parentOf(declarator);
  return FRAMEWORK_EXPORTS.has(name) && declaration !== null && parentOf(declaration)?.type === "ExportNamedDeclaration";
}

/** Whether somebody else names the keys: the object is loose, or a key is in snake_case. */
function isForeignShape(call: ESTree.CallExpression, shape: Node | null, source: SourceCode): boolean {
  return zodFactory(call.callee, source) === "looseObject" || shape?.type === "ObjectExpression" &&
    shape.properties.some((field) => field.type === "Property" && SNAKE_CASE.test(getPropertyName(field) ?? ""));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Put the unit in the name of a numeric time span.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      nameUnit: "`{{name}}` does not say its unit. Put the unit in the name: `{{example}}` if the number is in milliseconds.",
      nameTimerUnit: "`{{timer}}` reads `{{name}}` as milliseconds, but the name does not say so. Put the unit in the name, for example `{{example}}`.",
      nameSeconds: "`{{name}}` holds seconds, but the name does not say so, and JavaScript counts time in milliseconds. Name the variable `{{example}}`.",
      nameDefaultUnit: "`{{name}}` does not say its unit. Put the unit in the name: `{{example}}` if the number is in milliseconds. If callers or a library choose the property name, rename only the variable: `{ {{name}}: {{example}} = … }`.",
      nameKeyUnit: "`{{name}}` does not say its unit. For a control such as a timeout, count in milliseconds and name it `{{example}}`; for another time span, put its unit in the name. If other programs already use this key, keep it and state the unit in `.describe()`.",
    },
  },
  createOnce(context) {
    /** A default and a timer, or two timers, can lead to the same variable. */
    const checked = new WeakSet<Identifier>();

    function check(node: Identifier, owner: Node, messageId: "nameDefaultUnit" | "nameKeyUnit" | "nameTimerUnit" | "nameUnit", timer = ""): void {
      if (checked.has(node)) return;
      checked.add(node);
      const { name } = node;
      if (statesUnit(owner, name, context.sourceCode)) return;
      const example = name === name.toUpperCase() ? `${name}_MS` : name.includes("_") ? `${name}_ms` : `${name}Ms`;
      context.report({ node, messageId, data: { name, example, timer } });
    }

    // Apart from `check`, because a timer may read the same variable with the wrong unit.
    function checkSeconds(variable: Node, value: Node, owner: Node): void {
      if (variable.type !== "Identifier" || !isPlainNumberType(variable.typeAnnotation?.typeAnnotation)) return;
      const { name } = variable;
      if (!saysNoUnit(name) || DEFINED_IN_SECONDS.test(name) || !isSecondsValue(value, context.sourceCode) || statesUnit(owner, name, context.sourceCode)) return;
      const suffix = name === name.toUpperCase() ? "_SECONDS" : SNAKE_CASE.test(name) ? "_seconds" : "Seconds";
      context.report({ node: variable, messageId: "nameSeconds", data: { name, example: `${name}${suffix}` } });
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return isGeneratedFile(file, context.sourceCode.text) || isTestFile(file, ["fixtureTree"]) ? false : undefined;
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const { id, init } = node;
        if (id.type === "Identifier" && isUnitless(id) && isPositiveNumber(init) && !isFrameworkExport(id.name, node)) {
          check(id, node, "nameUnit");
        }
        if (init !== null && id.type === "Identifier" && !isFrameworkExport(id.name, node)) checkSeconds(id, init, node);
      },
      AssignmentPattern(node: ESTree.AssignmentPattern): void {
        const { left, right } = node;
        const property = parentOf(node);
        const isShorthand = property?.type === "Property" && property.shorthand;
        if (isShorthand && isWireProperty(context.sourceCode, property.key)) return;
        checkSeconds(left, right, node);
        if (left.type !== "Identifier" || !isUnitless(left) || !isPositiveNumber(right)) return;
        check(left, node, isShorthand ? "nameDefaultUnit" : "nameUnit");
      },
      CallExpression(node: ESTree.CallExpression): void {
        const read = nativeTimerDelay(node, context.sourceCode, saysNoUnit);
        if (read !== null) {
          const { isShorthand, timer, variable } = read;
          const isSpan = variable.name === "interval" || hidesUnit(variable.name);
          const messageId = isSpan ? "nameUnit" : "nameTimerUnit";
          check(variable, variable, isShorthand ? "nameDefaultUnit" : messageId, timer);
        }
        let isForeign: boolean | undefined;
        for (const key of zodNumberKeys(node, context.sourceCode)) {
          if (!hidesUnit(key.name)) continue;
          isForeign ??= isForeignShape(node, parentOf(key.parent), context.sourceCode);
          // Environment variables are ours, also beside one such as `no_proxy`.
          if (!isForeign || key.name === key.name.toUpperCase()) check(key, key.parent, "nameKeyUnit");
        }
      },
    };
  },
});
